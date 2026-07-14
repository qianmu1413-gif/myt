#!/usr/bin/env python3
"""Frida-based XHS app-layer audit for authorized CTF/test devices.

The tool records two evidence streams from the target app process:

* device APIs that the app reads or attempts to read
* app-layer HTTP request/response boundaries visible from Java/OkHttp hooks

Sensitive values are redacted by default.  Use only in authorized test slots.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from typing import Any


DEFAULT_PACKAGE = "com.xingin.xhs"
DEFAULT_OUT_ROOT = Path("run-logs/xhs-app-layer-audit")
SENSITIVE_KEYS = (
    "authorization",
    "cookie",
    "device_id",
    "imei",
    "imsi",
    "oaid",
    "phone",
    "session",
    "sid",
    "token",
    "x-b3",
    "x-common",
    "x-s",
    "x-sign",
    "x-t",
)
ENV_KEYWORDS = (
    "android_id",
    "appops",
    "api_level",
    "app_list",
    "baseband",
    "battery",
    "bssid",
    "build",
    "brand",
    "carrier",
    "clipboard",
    "cpu",
    "device",
    "fingerprint",
    "hardware",
    "imei",
    "imsi",
    "locale",
    "location",
    "mac",
    "manufacturer",
    "media",
    "model",
    "network",
    "oaid",
    "operator",
    "package",
    "permission",
    "phone",
    "prop",
    "resolution",
    "root",
    "sensor",
    "sim",
    "storage",
    "ssid",
    "system",
    "timezone",
    "vpn",
    "wifi",
)
RISK_KEYWORDS = (
    "abnormal",
    "ban",
    "block",
    "captcha",
    "challenge",
    "device_risk",
    "limit",
    "penalty",
    "policy",
    "publish",
    "restricted",
    "review",
    "risk",
    "safe",
    "score",
    "spam",
    "trust",
    "verify",
    "visibility",
    "不可见",
    "安全",
    "审核",
    "封",
    "异常",
    "限制",
    "账号",
    "验证",
    "风控",
)


FRIDA_SCRIPT = r"""
'use strict';

var options = __OPTIONS__;
var maxBody = options.maxBody || 4096;
var captureBodies = !!options.captureBodies;
var nativeTls = !!options.nativeTls;
var seen = {};

function now() { return Date.now(); }

function sendEvent(type, payload) {
  payload = payload || {};
  payload.type = type;
  payload.ts = now();
  send(payload);
}

function s(value) {
  try {
    if (value === null || value === undefined) return String(value);
    var text = value.toString();
    if (text.length > 1200) return text.substring(0, 1200) + '...';
    return text;
  } catch (e) {
    return '<toString-error:' + e + '>';
  }
}

function once(key) {
  if (seen[key]) return false;
  seen[key] = true;
  return true;
}

function hookAll(className, methodName, eventName, argNames) {
  try {
    var cls = Java.use(className);
    var overloads = cls[methodName].overloads;
    overloads.forEach(function (ov) {
      ov.implementation = function () {
        var args = [];
        for (var i = 0; i < arguments.length; i++) args.push(s(arguments[i]));
        var ret;
        var threw = false;
        try {
          ret = ov.apply(this, arguments);
          return ret;
        } catch (e) {
          threw = true;
          throw e;
        } finally {
          try {
            sendEvent(eventName || 'device_api', {
              className: className,
              method: methodName,
              overload: ov.returnType.name + '(' + ov.argumentTypes.map(function (x) { return x.name; }).join(',') + ')',
              args: args,
              argNames: argNames || [],
              returnValue: threw ? '<threw>' : s(ret)
            });
          } catch (_) {}
        }
      };
    });
    sendEvent('hook_status', { hook: className + '.' + methodName, status: 'ok', overloads: overloads.length });
  } catch (e) {
    sendEvent('hook_status', { hook: className + '.' + methodName, status: 'skip', error: s(e) });
  }
}

function describeUri(uri) {
  var text = s(uri);
  var authority = '';
  var path = '';
  var category = 'other';
  try {
    authority = s(uri.getAuthority ? uri.getAuthority() : '');
    path = s(uri.getPath ? uri.getPath() : '');
  } catch (_) {}
  var joined = (authority + ' ' + path + ' ' + text).toLowerCase();
  if (joined.indexOf('media') >= 0) category = 'media';
  if (joined.indexOf('contacts') >= 0) category = 'contacts';
  if (joined.indexOf('sms') >= 0 || joined.indexOf('mms') >= 0) category = 'messages';
  if (joined.indexOf('call_log') >= 0 || joined.indexOf('calls') >= 0) category = 'call_log';
  if (joined.indexOf('downloads') >= 0 || joined.indexOf('download') >= 0) category = 'downloads';
  return {
    uri: text.split('?')[0],
    authority: authority,
    path: path,
    category: category
  };
}

function pathCategory(value) {
  var text = s(value);
  var lower = text.toLowerCase();
  var category = 'other';
  if (lower.indexOf('/dcim') >= 0 || lower.indexOf('/camera') >= 0) category = 'camera';
  else if (lower.indexOf('/pictures') >= 0 || lower.indexOf('/screenshot') >= 0) category = 'pictures';
  else if (lower.indexOf('/download') >= 0) category = 'downloads';
  else if (lower.indexOf('/movies') >= 0 || lower.indexOf('/video') >= 0) category = 'video';
  else if (lower.indexOf('/music') >= 0 || lower.indexOf('/audio') >= 0) category = 'audio';
  else if (lower.indexOf('/storage') >= 0 || lower.indexOf('/sdcard') >= 0 || lower.indexOf('/mnt/runtime') >= 0) category = 'external_storage';
  else if (lower.indexOf('/proc') >= 0) category = 'proc';
  else if (lower.indexOf('/sys') >= 0) category = 'sys';
  else if (lower.indexOf('build.prop') >= 0) category = 'build_prop';
  else if (lower.indexOf('/data/data/com.xingin.xhs') >= 0) category = 'xhs_app_data';
  return category;
}

function safePath(value) {
  var text = s(value);
  var lower = text.toLowerCase();
  var known = [
    ['/storage/emulated/0/dcim', '/sdcard/DCIM/...'],
    ['/sdcard/dcim', '/sdcard/DCIM/...'],
    ['/storage/emulated/0/pictures', '/sdcard/Pictures/...'],
    ['/sdcard/pictures', '/sdcard/Pictures/...'],
    ['/storage/emulated/0/download', '/sdcard/Download/...'],
    ['/sdcard/download', '/sdcard/Download/...'],
    ['/storage/emulated/0/movies', '/sdcard/Movies/...'],
    ['/sdcard/movies', '/sdcard/Movies/...'],
    ['/storage/emulated/0/music', '/sdcard/Music/...'],
    ['/sdcard/music', '/sdcard/Music/...'],
    ['/data/data/com.xingin.xhs', '/data/data/com.xingin.xhs/...'],
    ['/proc', '/proc/...'],
    ['/sys', '/sys/...']
  ];
  for (var i = 0; i < known.length; i++) {
    if (lower.indexOf(known[i][0]) === 0) return known[i][1];
  }
  return '<path-redacted>';
}

function arrayLength(value) {
  try {
    if (value === null || value === undefined) return 0;
    return value.length || 0;
  } catch (_) {
    return -1;
  }
}

function safeCursorCount(cursor) {
  try {
    if (cursor === null || cursor === undefined) return -1;
    return cursor.getCount();
  } catch (_) {
    return -1;
  }
}

function logContentOpen(className, methodName, overload, args, ret, threw) {
  try {
    var uri = args.length > 0 ? args[0] : null;
    var mode = '';
    if (args.length > 1 && args[1] !== null && args[1] !== undefined) mode = s(args[1]);
    var info = describeUri(uri);
    sendEvent('content_provider_open', {
      className: className,
      method: methodName,
      overload: overload.returnType.name + '(' + overload.argumentTypes.map(function (x) { return x.name; }).join(',') + ')',
      uri: info.uri,
      authority: info.authority,
      path: info.path,
      category: info.category,
      mode: mode,
      returned: threw ? '<threw>' : (ret ? '<non-null>' : '<null>'),
      threw: threw
    });
  } catch (_) {}
}

function hookContentResolverOpen() {
  [
    ['android.content.ContentResolver', ['openInputStream', 'openOutputStream', 'openFileDescriptor', 'openAssetFileDescriptor', 'openTypedAssetFileDescriptor']],
    ['android.content.ContentProviderClient', ['openFile', 'openAssetFile']]
  ].forEach(function (item) {
    var className = item[0];
    var methods = item[1];
    try {
      var cls = Java.use(className);
      methods.forEach(function (methodName) {
        try {
          if (!cls[methodName]) return;
          cls[methodName].overloads.forEach(function (ov) {
            ov.implementation = function () {
              var ret;
              var threw = false;
              try {
                ret = ov.apply(this, arguments);
                return ret;
              } catch (e) {
                threw = true;
                throw e;
              } finally {
                logContentOpen(className, methodName, ov, arguments, ret, threw);
              }
            };
          });
          sendEvent('hook_status', { hook: className + '.' + methodName, status: 'ok', overloads: cls[methodName].overloads.length });
        } catch (e) {
          sendEvent('hook_status', { hook: className + '.' + methodName, status: 'skip', error: s(e) });
        }
      });
    } catch (e) {
      sendEvent('hook_status', { hook: className + ' content open hooks', status: 'skip', error: s(e) });
    }
  });
}

function hookContentResolverQuery() {
  try {
    var Resolver = Java.use('android.content.ContentResolver');
    Resolver.query.overloads.forEach(function (ov) {
      ov.implementation = function () {
        var uri = arguments.length > 0 ? arguments[0] : null;
        var projection = arguments.length > 1 ? arguments[1] : null;
        var ret;
        var threw = false;
        try {
          ret = ov.apply(this, arguments);
          return ret;
        } catch (e) {
          threw = true;
          throw e;
        } finally {
          try {
            var info = describeUri(uri);
            sendEvent('content_provider_query', {
              className: 'android.content.ContentResolver',
              method: 'query',
              overload: ov.returnType.name + '(' + ov.argumentTypes.map(function (x) { return x.name; }).join(',') + ')',
              uri: info.uri,
              authority: info.authority,
              path: info.path,
              category: info.category,
              projectionCount: arrayLength(projection),
              hasSelection: arguments.length > 2 && arguments[2] !== null && arguments[2] !== undefined,
              selectionArgCount: arguments.length > 3 ? arrayLength(arguments[3]) : 0,
              resultCount: threw ? -1 : safeCursorCount(ret),
              threw: threw
            });
          } catch (_) {}
        }
      };
    });
    sendEvent('hook_status', { hook: 'android.content.ContentResolver.query', status: 'ok', overloads: Resolver.query.overloads.length });
  } catch (e) {
    sendEvent('hook_status', { hook: 'android.content.ContentResolver.query', status: 'skip', error: s(e) });
  }

  try {
    var Client = Java.use('android.content.ContentProviderClient');
    Client.query.overloads.forEach(function (ov) {
      ov.implementation = function () {
        var uri = arguments.length > 0 ? arguments[0] : null;
        var projection = arguments.length > 1 ? arguments[1] : null;
        var ret;
        var threw = false;
        try {
          ret = ov.apply(this, arguments);
          return ret;
        } catch (e) {
          threw = true;
          throw e;
        } finally {
          try {
            var info = describeUri(uri);
            sendEvent('content_provider_query', {
              className: 'android.content.ContentProviderClient',
              method: 'query',
              overload: ov.returnType.name + '(' + ov.argumentTypes.map(function (x) { return x.name; }).join(',') + ')',
              uri: info.uri,
              authority: info.authority,
              path: info.path,
              category: info.category,
              projectionCount: arrayLength(projection),
              hasSelection: arguments.length > 2 && arguments[2] !== null && arguments[2] !== undefined,
              selectionArgCount: arguments.length > 3 ? arrayLength(arguments[3]) : 0,
              resultCount: threw ? -1 : safeCursorCount(ret),
              threw: threw
            });
          } catch (_) {}
        }
      };
    });
    sendEvent('hook_status', { hook: 'android.content.ContentProviderClient.query', status: 'ok', overloads: Client.query.overloads.length });
  } catch (e) {
    sendEvent('hook_status', { hook: 'android.content.ContentProviderClient.query', status: 'skip', error: s(e) });
  }
}

function hookPermissionAndAppOps() {
  [
    ['android.content.ContextWrapper', ['checkSelfPermission', 'checkCallingOrSelfPermission', 'checkPermission']],
    ['android.app.ApplicationPackageManager', ['checkPermission']]
  ].forEach(function (item) {
    var className = item[0];
    item[1].forEach(function (methodName) {
      hookAll(className, methodName, 'permission_check', []);
    });
  });

  [
    'checkOp', 'checkOpNoThrow', 'noteOp', 'noteOpNoThrow',
    'checkOpRaw', 'unsafeCheckOp', 'unsafeCheckOpNoThrow'
  ].forEach(function (name) { hookAll('android.app.AppOpsManager', name, 'appops_check', []); });
}

function hookStorageAndFileProbes() {
  hookAll('android.os.Environment', 'getExternalStorageDirectory', 'storage_read', []);
  hookAll('android.os.Environment', 'getExternalStoragePublicDirectory', 'storage_read', ['type']);
  hookAll('android.os.Environment', 'getExternalStorageState', 'storage_read', []);
  hookAll('android.os.Environment', 'isExternalStorageManager', 'storage_read', []);

  try {
    var File = Java.use('java.io.File');
    ['exists', 'isFile', 'isDirectory', 'list', 'listFiles', 'canRead', 'length', 'lastModified'].forEach(function (methodName) {
      try {
        File[methodName].overloads.forEach(function (ov) {
          ov.implementation = function () {
            var text = s(this.getPath());
            var cat = pathCategory(text);
            var ret;
            var threw = false;
            try {
              ret = ov.apply(this, arguments);
              return ret;
            } catch (e) {
              threw = true;
              throw e;
            } finally {
              if (cat !== 'other') {
                sendEvent('file_probe', {
                  method: methodName,
                  path: safePath(text),
                  category: cat,
                  returned: threw ? '<threw>' : s(ret),
                  threw: threw
                });
              }
            }
          };
        });
        sendEvent('hook_status', { hook: 'java.io.File.' + methodName, status: 'ok', overloads: File[methodName].overloads.length });
      } catch (e) {
        sendEvent('hook_status', { hook: 'java.io.File.' + methodName, status: 'skip', error: s(e) });
      }
    });
  } catch (e) {
    sendEvent('hook_status', { hook: 'java.io.File probes', status: 'skip', error: s(e) });
  }
}

function hookClipboardPrivacySafe() {
  try {
    var Clipboard = Java.use('android.content.ClipboardManager');
    Clipboard.getPrimaryClip.overloads.forEach(function (ov) {
      ov.implementation = function () {
        var ret = ov.apply(this, arguments);
        var count = 0;
        try { count = ret ? ret.getItemCount() : 0; } catch (_) {}
        sendEvent('clipboard_read', { method: 'getPrimaryClip', itemCount: count });
        return ret;
      };
    });
    Clipboard.getText.overloads.forEach(function (ov) {
      ov.implementation = function () {
        var ret = ov.apply(this, arguments);
        var len = 0;
        try { len = ret ? s(ret).length : 0; } catch (_) {}
        sendEvent('clipboard_read', { method: 'getText', textLength: len });
        return ret;
      };
    });
    sendEvent('hook_status', { hook: 'android.content.ClipboardManager privacy-safe', status: 'ok' });
  } catch (e) {
    sendEvent('hook_status', { hook: 'android.content.ClipboardManager privacy-safe', status: 'skip', error: s(e) });
  }
}

function snapshotBuild() {
  try {
    var Build = Java.use('android.os.Build');
    var VERSION = Java.use('android.os.Build$VERSION');
    sendEvent('build_snapshot', {
      brand: s(Build.BRAND.value),
      manufacturer: s(Build.MANUFACTURER.value),
      model: s(Build.MODEL.value),
      product: s(Build.PRODUCT.value),
      device: s(Build.DEVICE.value),
      board: s(Build.BOARD.value),
      hardware: s(Build.HARDWARE.value),
      fingerprint: s(Build.FINGERPRINT.value),
      id: s(Build.ID.value),
      display: s(Build.DISPLAY.value),
      tags: s(Build.TAGS.value),
      type: s(Build.TYPE.value),
      sdk: s(VERSION.SDK_INT.value),
      release: s(VERSION.RELEASE.value)
    });
  } catch (e) {
    sendEvent('hook_status', { hook: 'Build snapshot', status: 'skip', error: s(e) });
  }
}

function hookDeviceApis() {
  snapshotBuild();

  hookAll('android.os.SystemProperties', 'get', 'system_property', ['key']);
  hookAll('android.os.SystemProperties', 'getInt', 'system_property', ['key']);
  hookAll('android.os.SystemProperties', 'getLong', 'system_property', ['key']);
  hookAll('android.os.SystemProperties', 'getBoolean', 'system_property', ['key']);

  hookAll('android.provider.Settings$Secure', 'getString', 'settings_read', ['resolver', 'name']);
  hookAll('android.provider.Settings$Global', 'getString', 'settings_read', ['resolver', 'name']);
  hookAll('android.provider.Settings$System', 'getString', 'settings_read', ['resolver', 'name']);
  hookAll('android.provider.Settings$Secure', 'getInt', 'settings_read', ['resolver', 'name']);
  hookAll('android.provider.Settings$Global', 'getInt', 'settings_read', ['resolver', 'name']);
  hookAll('android.provider.Settings$System', 'getInt', 'settings_read', ['resolver', 'name']);

  [
    'getDeviceId', 'getImei', 'getMeid', 'getSubscriberId', 'getSimSerialNumber',
    'getLine1Number', 'getNetworkOperator', 'getSimOperator', 'getNetworkOperatorName',
    'getSimOperatorName', 'getSimCountryIso', 'getSimState', 'getPhoneType',
    'getDataNetworkType', 'getNetworkType', 'getCellLocation', 'getAllCellInfo'
  ].forEach(function (name) { hookAll('android.telephony.TelephonyManager', name, 'telephony_read', []); });

  hookAll('java.net.NetworkInterface', 'getNetworkInterfaces', 'network_interface', []);
  hookAll('java.net.NetworkInterface', 'getByName', 'network_interface', ['name']);
  hookAll('java.net.NetworkInterface', 'getHardwareAddress', 'network_interface', []);
  hookAll('java.net.NetworkInterface', 'getName', 'network_interface', []);
  hookAll('java.net.NetworkInterface', 'getDisplayName', 'network_interface', []);

  hookAll('android.net.wifi.WifiManager', 'getConnectionInfo', 'wifi_read', []);
  hookAll('android.net.wifi.WifiManager', 'getScanResults', 'wifi_read', []);
  hookAll('android.net.wifi.WifiInfo', 'getSSID', 'wifi_read', []);
  hookAll('android.net.wifi.WifiInfo', 'getBSSID', 'wifi_read', []);
  hookAll('android.net.wifi.WifiInfo', 'getMacAddress', 'wifi_read', []);

  hookAll('android.net.ConnectivityManager', 'getActiveNetwork', 'network_read', []);
  hookAll('android.net.ConnectivityManager', 'getActiveNetworkInfo', 'network_read', []);
  hookAll('android.net.ConnectivityManager', 'getNetworkCapabilities', 'network_read', ['network']);
  hookAll('android.net.ConnectivityManager', 'getAllNetworks', 'network_read', []);

  hookAll('android.location.LocationManager', 'getLastKnownLocation', 'location_read', ['provider']);
  hookAll('android.location.LocationManager', 'requestLocationUpdates', 'location_read', []);

  hookClipboardPrivacySafe();

  hookAll('android.hardware.SensorManager', 'getSensorList', 'sensor_read', ['type']);
  hookAll('android.hardware.SensorManager', 'getDefaultSensor', 'sensor_read', ['type']);

  hookAll('android.app.ApplicationPackageManager', 'getInstalledPackages', 'package_read', []);
  hookAll('android.app.ApplicationPackageManager', 'getInstalledApplications', 'package_read', []);
  hookAll('android.app.ApplicationPackageManager', 'getPackageInfo', 'package_read', ['packageName']);
  hookAll('android.app.ApplicationPackageManager', 'getApplicationInfo', 'package_read', ['packageName']);
  hookAll('android.app.ApplicationPackageManager', 'getPackagesForUid', 'package_read', ['uid']);
  hookAll('android.app.ApplicationPackageManager', 'queryIntentActivities', 'package_read', ['intent', 'flags']);
  hookAll('android.app.ApplicationPackageManager', 'queryIntentServices', 'package_read', ['intent', 'flags']);
  hookAll('android.app.ApplicationPackageManager', 'queryBroadcastReceivers', 'package_read', ['intent', 'flags']);
  hookAll('android.app.ApplicationPackageManager', 'resolveActivity', 'package_read', ['intent', 'flags']);

  hookAll('android.app.usage.UsageStatsManager', 'queryUsageStats', 'usage_stats_read', []);
  hookAll('android.app.usage.UsageStatsManager', 'queryEvents', 'usage_stats_read', []);
  hookAll('android.app.ActivityManager', 'getRunningAppProcesses', 'activity_state_read', []);
  hookAll('android.app.ActivityManager', 'getRecentTasks', 'activity_state_read', []);
  hookAll('android.app.ActivityManager', 'getRunningTasks', 'activity_state_read', []);

  hookAll('java.util.Locale', 'getDefault', 'locale_read', []);
  hookAll('java.util.TimeZone', 'getDefault', 'timezone_read', []);
  hookAll('android.view.Display', 'getMetrics', 'display_read', []);
  hookAll('android.view.Display', 'getRealMetrics', 'display_read', []);
  hookPermissionAndAppOps();
  hookContentResolverQuery();
  hookContentResolverOpen();
  hookStorageAndFileProbes();

  hookAll('java.lang.Runtime', 'exec', 'command_exec', ['command']);

  try {
    var FileInputStream = Java.use('java.io.FileInputStream');
    FileInputStream.$init.overload('java.lang.String').implementation = function (path) {
      var text = s(path);
      if (text.indexOf('/proc') >= 0 || text.indexOf('/sys') >= 0 || text.indexOf('build.prop') >= 0) {
        sendEvent('file_read', { path: text });
      }
      return this.$init(path);
    };
    FileInputStream.$init.overload('java.io.File').implementation = function (file) {
      var text = s(file);
      if (text.indexOf('/proc') >= 0 || text.indexOf('/sys') >= 0 || text.indexOf('build.prop') >= 0) {
        sendEvent('file_read', { path: text });
      }
      return this.$init(file);
    };
    sendEvent('hook_status', { hook: 'java.io.FileInputStream.$init', status: 'ok' });
  } catch (e) {
    sendEvent('hook_status', { hook: 'java.io.FileInputStream.$init', status: 'skip', error: s(e) });
  }
}

function headersToObject(headers) {
  var out = {};
  try {
    var size = headers.size();
    for (var i = 0; i < size; i++) out[s(headers.name(i))] = s(headers.value(i));
  } catch (e) {
    out['<headers-error>'] = s(e);
  }
  return out;
}

function requestBodyText(body) {
  if (!captureBodies || body === null || body === undefined) return '';
  try {
    var len = body.contentLength();
    if (len > maxBody || len < 0) return '<body-skipped length=' + len + '>';
    var Buffer = Java.use('okio.Buffer');
    var buffer = Buffer.$new();
    body.writeTo(buffer);
    var text = buffer.readUtf8();
    if (text.length > maxBody) return text.substring(0, maxBody) + '...';
    return text;
  } catch (e) {
    return '<body-error:' + e + '>';
  }
}

function logRequest(req, source) {
  try {
    if (!req) return;
    var body = req.body();
    sendEvent('http_request', {
      source: source,
      method: s(req.method()),
      url: s(req.url()),
      headers: headersToObject(req.headers()),
      bodyContentType: body ? s(body.contentType()) : '',
      bodyContentLength: body ? s(body.contentLength()) : '',
      body: requestBodyText(body)
    });
  } catch (e) {
    sendEvent('http_error', { source: source, error: s(e) });
  }
}

function logResponse(resp, source, bodyText) {
  try {
    if (!resp) return;
    var req = resp.request();
    sendEvent('http_response', {
      source: source,
      method: req ? s(req.method()) : '',
      url: req ? s(req.url()) : '',
      code: s(resp.code()),
      message: s(resp.message()),
      headers: headersToObject(resp.headers()),
      body: bodyText || ''
    });
  } catch (e) {
    sendEvent('http_error', { source: source, error: s(e) });
  }
}

function hookOkHttp() {
  try {
    var Client = Java.use('okhttp3.OkHttpClient');
    var newCall = Client.newCall.overload('okhttp3.Request');
    newCall.implementation = function (req) {
      logRequest(req, 'OkHttpClient.newCall');
      return newCall.call(this, req);
    };
    sendEvent('hook_status', { hook: 'okhttp3.OkHttpClient.newCall', status: 'ok' });
  } catch (e) {
    sendEvent('hook_status', { hook: 'okhttp3.OkHttpClient.newCall', status: 'skip', error: s(e) });
  }

  try {
    var RealCall = Java.use('okhttp3.RealCall');
    var execute = RealCall.execute.overload();
    execute.implementation = function () {
      try { logRequest(this.request(), 'RealCall.execute'); } catch (_) {}
      var resp = execute.call(this);
      logResponse(resp, 'RealCall.execute', '');
      return resp;
    };
    var enqueue = RealCall.enqueue.overload('okhttp3.Callback');
    enqueue.implementation = function (cb) {
      try { logRequest(this.request(), 'RealCall.enqueue'); } catch (_) {}
      return enqueue.call(this, cb);
    };
    sendEvent('hook_status', { hook: 'okhttp3.RealCall', status: 'ok' });
  } catch (e) {
    sendEvent('hook_status', { hook: 'okhttp3.RealCall', status: 'skip', error: s(e) });
  }

  try {
    var ResponseBody = Java.use('okhttp3.ResponseBody');
    var stringMethod = ResponseBody.string.overload();
    stringMethod.implementation = function () {
      var text = stringMethod.call(this);
      sendEvent('http_response_body', {
        source: 'ResponseBody.string',
        contentType: s(this.contentType()),
        contentLength: s(this.contentLength()),
        body: text.length > maxBody ? text.substring(0, maxBody) + '...' : text
      });
      return text;
    };
    sendEvent('hook_status', { hook: 'okhttp3.ResponseBody.string', status: 'ok' });
  } catch (e) {
    sendEvent('hook_status', { hook: 'okhttp3.ResponseBody.string', status: 'skip', error: s(e) });
  }
}

function hookJavaUrl() {
  hookAll('java.net.URL', 'openConnection', 'http_url_connection', []);
  hookAll('javax.net.ssl.HttpsURLConnection', 'getInputStream', 'http_url_connection', []);
  hookAll('javax.net.ssl.HttpsURLConnection', 'getOutputStream', 'http_url_connection', []);
  hookAll('javax.net.ssl.HttpsURLConnection', 'getResponseCode', 'http_url_connection', []);
}

function hookWebView() {
  hookAll('android.webkit.WebView', 'loadUrl', 'webview', ['url']);
  hookAll('android.webkit.WebView', 'postUrl', 'webview', ['url', 'postData']);
  hookAll('android.webkit.WebView', 'evaluateJavascript', 'webview', ['script']);
}

function riskishText(value) {
  var text = s(value);
  if (!text || text === 'null' || text === 'undefined') return false;
  return /risk|alert|abnormal|ban|block|captcha|challenge|limit|penalty|policy|publish|restricted|review|safe|spam|verify|visibility|账号|异常|限制|审核|验证|安全|风控|发布|笔记|不可见|违规|申诉|封/i.test(text);
}

function sendUiPrompt(source, text, extra) {
  try {
    text = s(text);
    if (!text || text === 'null' || text === 'undefined') return;
    var payload = extra || {};
    payload.source = source;
    payload.text = text;
    sendEvent('ui_prompt', payload);
  } catch (_) {}
}

function textFromResource(context, resId) {
  try {
    if (!context || !resId) return '<res:' + resId + '>';
    return s(context.getResources().getText(resId));
  } catch (e) {
    return '<res:' + resId + '>';
  }
}

function hookUiPrompts() {
  try {
    var Toast = Java.use('android.widget.Toast');
    var makeTextChar = Toast.makeText.overload('android.content.Context', 'java.lang.CharSequence', 'int');
    makeTextChar.implementation = function (context, text, duration) {
      sendUiPrompt('Toast.makeText', text, { duration: s(duration) });
      return makeTextChar.call(this, context, text, duration);
    };
    var makeTextRes = Toast.makeText.overload('android.content.Context', 'int', 'int');
    makeTextRes.implementation = function (context, resId, duration) {
      sendUiPrompt('Toast.makeText', textFromResource(context, resId), { resId: s(resId), duration: s(duration) });
      return makeTextRes.call(this, context, resId, duration);
    };
    var show = Toast.show.overload();
    show.implementation = function () {
      sendUiPrompt('Toast.show', '<show>');
      return show.call(this);
    };
    sendEvent('hook_status', { hook: 'android.widget.Toast', status: 'ok' });
  } catch (e) {
    sendEvent('hook_status', { hook: 'android.widget.Toast', status: 'skip', error: s(e) });
  }

  try {
    var Builder = Java.use('android.app.AlertDialog$Builder');
    [
      ['setTitle', ['java.lang.CharSequence']],
      ['setTitle', ['int']],
      ['setMessage', ['java.lang.CharSequence']],
      ['setMessage', ['int']],
      ['setPositiveButton', ['java.lang.CharSequence', 'android.content.DialogInterface$OnClickListener']],
      ['setNegativeButton', ['java.lang.CharSequence', 'android.content.DialogInterface$OnClickListener']],
      ['setNeutralButton', ['java.lang.CharSequence', 'android.content.DialogInterface$OnClickListener']]
    ].forEach(function (item) {
      try {
        var name = item[0];
        var ov = Builder[name].overload.apply(Builder[name], item[1]);
        ov.implementation = function () {
          var text = item[1][0] === 'int' ? textFromResource(this.getContext ? this.getContext() : null, arguments[0]) : s(arguments[0]);
          sendUiPrompt('AlertDialog.Builder.' + name, text);
          return ov.apply(this, arguments);
        };
      } catch (_) {}
    });
    sendEvent('hook_status', { hook: 'android.app.AlertDialog$Builder', status: 'ok' });
  } catch (e) {
    sendEvent('hook_status', { hook: 'android.app.AlertDialog$Builder', status: 'skip', error: s(e) });
  }

  try {
    var Snackbar = Java.use('com.google.android.material.snackbar.Snackbar');
    var makeChar = Snackbar.make.overload('android.view.View', 'java.lang.CharSequence', 'int');
    makeChar.implementation = function (view, text, duration) {
      sendUiPrompt('Snackbar.make', text, { duration: s(duration) });
      return makeChar.call(this, view, text, duration);
    };
    var makeRes = Snackbar.make.overload('android.view.View', 'int', 'int');
    makeRes.implementation = function (view, resId, duration) {
      var context = null;
      try { context = view.getContext(); } catch (_) {}
      sendUiPrompt('Snackbar.make', textFromResource(context, resId), { resId: s(resId), duration: s(duration) });
      return makeRes.call(this, view, resId, duration);
    };
    sendEvent('hook_status', { hook: 'com.google.android.material.snackbar.Snackbar', status: 'ok' });
  } catch (e) {
    sendEvent('hook_status', { hook: 'com.google.android.material.snackbar.Snackbar', status: 'skip', error: s(e) });
  }

  try {
    var TextView = Java.use('android.widget.TextView');
    var setTextChar = TextView.setText.overload('java.lang.CharSequence');
    setTextChar.implementation = function (text) {
      if (riskishText(text)) sendUiPrompt('TextView.setText', text, { className: s(this.getClass().getName()) });
      return setTextChar.call(this, text);
    };
    var setTextBuffer = TextView.setText.overload('java.lang.CharSequence', 'android.widget.TextView$BufferType');
    setTextBuffer.implementation = function (text, bufferType) {
      if (riskishText(text)) sendUiPrompt('TextView.setText', text, { className: s(this.getClass().getName()), bufferType: s(bufferType) });
      return setTextBuffer.call(this, text, bufferType);
    };
    sendEvent('hook_status', { hook: 'android.widget.TextView.setText', status: 'ok' });
  } catch (e) {
    sendEvent('hook_status', { hook: 'android.widget.TextView.setText', status: 'skip', error: s(e) });
  }

  try {
    var View = Java.use('android.view.View');
    var setCd = View.setContentDescription.overload('java.lang.CharSequence');
    setCd.implementation = function (text) {
      if (riskishText(text)) sendUiPrompt('View.setContentDescription', text, { className: s(this.getClass().getName()) });
      return setCd.call(this, text);
    };
    sendEvent('hook_status', { hook: 'android.view.View.setContentDescription', status: 'ok' });
  } catch (e) {
    sendEvent('hook_status', { hook: 'android.view.View.setContentDescription', status: 'skip', error: s(e) });
  }
}

function maybeText(ptr, len) {
  var capped = Math.min(len, maxBody);
  try {
    var text = Memory.readUtf8String(ptr, capped);
    if (text === null) return '';
    return text;
  } catch (e) {
    try {
      return hexdump(ptr, { offset: 0, length: Math.min(capped, 256), header: false, ansi: false });
    } catch (_) {
      return '';
    }
  }
}

function interesting(text) {
  if (!text) return false;
  return /HTTP\/|GET |POST |PUT |PATCH |DELETE |\{|"code"|"message"|"msg"|xiaohongshu|rnote|xhscdn|rednote|risk|review|captcha|风控|审核|异常/i.test(text);
}

function findExport(name) {
  try {
    if (Module.findGlobalExportByName) return Module.findGlobalExportByName(name);
  } catch (_) {}
  try {
    if (Module.findExportByName) return Module.findExportByName(null, name);
  } catch (_) {}
  return null;
}

function hookNativeTls() {
  if (!nativeTls) return;
  [
    ['SSL_write', 'out'],
    ['SSL_write_ex', 'out_ex'],
    ['SSL_read', 'in'],
    ['SSL_read_ex', 'in_ex']
  ].forEach(function (item) {
    var name = item[0];
    var direction = item[1];
    var addr = findExport(name);
    if (!addr) {
      sendEvent('hook_status', { hook: name, status: 'skip', error: 'export not found' });
      return;
    }
    Interceptor.attach(addr, {
      onEnter: function (args) {
        this.buf = args[1];
        this.lenArg = args[2];
        if (direction === 'out' || direction === 'out_ex') {
          var len = direction === 'out' ? args[2].toInt32() : args[2].toInt32();
          var text = maybeText(args[1], len);
          if (interesting(text)) sendEvent('native_tls', { direction: 'write', symbol: name, length: len, data: text });
        }
      },
      onLeave: function (retval) {
        if (direction === 'in') {
          var len = retval.toInt32();
          if (len > 0) {
            var text = maybeText(this.buf, len);
            if (interesting(text)) sendEvent('native_tls', { direction: 'read', symbol: name, length: len, data: text });
          }
        } else if (direction === 'in_ex') {
          try {
            var ok = retval.toInt32();
            var len = this.lenArg.readULong();
            if (ok && len > 0) {
              var text = maybeText(this.buf, len);
              if (interesting(text)) sendEvent('native_tls', { direction: 'read', symbol: name, length: len, data: text });
            }
          } catch (_) {}
        }
      }
    });
    sendEvent('hook_status', { hook: name, status: 'ok' });
  });
}

var javaAttempts = 0;
function startJavaHooksWhenReady() {
  if (typeof Java === 'undefined' || !Java.available) {
    javaAttempts += 1;
    if (javaAttempts === 1 || javaAttempts % 10 === 0) {
      sendEvent('hook_status', { hook: 'Java runtime', status: 'wait', attempts: javaAttempts });
    }
    if (javaAttempts < 80) {
      setTimeout(startJavaHooksWhenReady, 500);
    } else {
      sendEvent('hook_status', { hook: 'Java runtime', status: 'failed', error: 'Java is not available in this process' });
    }
    return;
  }
  Java.perform(function () {
    sendEvent('audit_started', { packageName: options.packageName, captureBodies: captureBodies, nativeTls: nativeTls });
    hookDeviceApis();
    hookOkHttp();
    hookJavaUrl();
    hookWebView();
    hookUiPrompts();
  });
}

setImmediate(function () {
  try {
    hookNativeTls();
  } catch (e) {
    sendEvent('hook_status', { hook: 'native TLS bootstrap', status: 'skip', error: s(e) });
  }
  startJavaHooksWhenReady();
});
"""


def ts_label() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def run(args: list[str], *, timeout: int = 30, check: bool = False) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if check and completed.returncode != 0:
        raise RuntimeError(
            f"command failed: {' '.join(args)}\nstdout={completed.stdout.strip()}\nstderr={completed.stderr.strip()}"
        )
    return completed


def adb(serial: str, *parts: str, timeout: int = 30, check: bool = False) -> subprocess.CompletedProcess[str]:
    return run(["adb", "-s", serial, *parts], timeout=timeout, check=check)


def adb_shell(serial: str, command: str, *, timeout: int = 30, check: bool = False) -> subprocess.CompletedProcess[str]:
    return adb(serial, "shell", command, timeout=timeout, check=check)


def ensure_adb(serial: str) -> None:
    if not shutil.which("adb"):
        raise SystemExit("adb not found in PATH")
    if ":" in serial:
        run(["adb", "connect", serial], timeout=10)


def mask_text(value: Any, *, reveal: bool = False) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = str(text)
    if reveal:
        return text[:12000]
    text = re.sub(r"(?i)(authorization|cookie|token|session|sid|x-s|x-t|x-sign)([\"'\s:=]+)([^\"'\s,;&]+)", r"\1\2***", text)
    text = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "1**********", text)
    text = re.sub(r"(?<!\d)\d{14,17}(?!\d)", lambda m: m.group(0)[:3] + "***" + m.group(0)[-3:], text)
    text = re.sub(r"(?i)(android_id|oaid|imei|imsi|device_id|uuid|udid)([\"'\s:=]+)([^\"'\s,;&]+)", r"\1\2***", text)
    return text[:12000]


def redact_obj(obj: Any, *, reveal: bool = False) -> Any:
    if reveal:
        return obj
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            if any(item in str(key).lower() for item in SENSITIVE_KEYS):
                out[key] = "***"
            else:
                out[key] = redact_obj(value, reveal=reveal)
        return out
    if isinstance(obj, list):
        return [redact_obj(item, reveal=reveal) for item in obj[:200]]
    if isinstance(obj, str):
        return mask_text(obj, reveal=False)
    return obj


def find_keywords(text: Any, keywords: tuple[str, ...]) -> list[str]:
    haystack = str(text).lower()
    return sorted({item for item in keywords if item.lower() in haystack})


def maybe_json(text: str) -> Any | None:
    data = (text or "").strip()
    if not data:
        return None
    try:
        return json.loads(data)
    except Exception:
        return None


def walk(obj: Any, prefix: str = "$") -> list[tuple[str, str, Any]]:
    rows: list[tuple[str, str, Any]] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}"
            rows.append((path, str(key), value))
            rows.extend(walk(value, path))
    elif isinstance(obj, list):
        for index, value in enumerate(obj[:200]):
            path = f"{prefix}[{index}]"
            rows.append((path, str(index), value))
            rows.extend(walk(value, path))
    return rows


class Collector:
    def __init__(self, out_dir: Path, reveal: bool = False) -> None:
        self.out_dir = out_dir
        self.reveal = reveal
        self.events_path = out_dir / "events.jsonl"
        self.events = self.events_path.open("a", encoding="utf-8")
        self.counts: collections.Counter[str] = collections.Counter()
        self.hook_status: list[dict[str, Any]] = []
        self.device_reads: list[dict[str, Any]] = []
        self.http_events: list[dict[str, Any]] = []
        self.risk_hits: list[dict[str, Any]] = []
        self.env_hits: list[dict[str, Any]] = []

    def close(self) -> None:
        self.events.close()

    def record(self, payload: dict[str, Any]) -> None:
        payload = redact_obj(payload, reveal=self.reveal)
        event_type = str(payload.get("type") or "message")
        self.counts[event_type] += 1
        self.events.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
        self.events.flush()

        if event_type == "hook_status":
            self.hook_status.append(payload)
        if event_type in {
            "build_snapshot",
            "system_property",
            "settings_read",
            "telephony_read",
            "network_interface",
            "wifi_read",
            "location_read",
            "clipboard_read",
            "sensor_read",
            "package_read",
            "usage_stats_read",
            "activity_state_read",
            "content_provider_query",
            "content_provider_open",
            "permission_check",
            "appops_check",
            "storage_read",
            "file_probe",
            "network_read",
            "locale_read",
            "timezone_read",
            "display_read",
            "file_read",
            "command_exec",
        }:
            self.device_reads.append(payload)
            self.scan_env(payload, source=event_type)
        if event_type.startswith("http") or event_type == "native_tls":
            self.http_events.append(payload)
            self.scan_http(payload)

    def scan_env(self, payload: dict[str, Any], *, source: str) -> None:
        hits = find_keywords(payload, ENV_KEYWORDS)
        if hits:
            self.env_hits.append({"source": source, "keywords": hits, "event": payload})

    def scan_http(self, payload: dict[str, Any]) -> None:
        body = str(payload.get("body") or payload.get("data") or "")
        parsed = maybe_json(body)
        if parsed is not None:
            for path, key, value in walk(parsed):
                env = find_keywords(key + " " + path, ENV_KEYWORDS)
                risk = find_keywords(key + " " + path + " " + str(value), RISK_KEYWORDS)
                if env:
                    self.env_hits.append(
                        {
                            "source": payload.get("type"),
                            "url": payload.get("url", ""),
                            "path": path,
                            "key": key,
                            "keywords": env,
                            "value": mask_text(value, reveal=self.reveal),
                        }
                    )
                if risk:
                    self.risk_hits.append(
                        {
                            "source": payload.get("type"),
                            "url": payload.get("url", ""),
                            "path": path,
                            "key": key,
                            "keywords": risk,
                            "value": mask_text(value, reveal=self.reveal),
                        }
                    )
        else:
            risk = find_keywords(body, RISK_KEYWORDS)
            env = find_keywords(body, ENV_KEYWORDS)
            if env:
                self.env_hits.append(
                    {"source": payload.get("type"), "url": payload.get("url", ""), "keywords": env, "sample": mask_text(body)}
                )
            if risk:
                self.risk_hits.append(
                    {"source": payload.get("type"), "url": payload.get("url", ""), "keywords": risk, "sample": mask_text(body)}
                )

    def write_outputs(self, meta: dict[str, Any]) -> None:
        java_started = self.counts.get("audit_started", 0) > 0
        java_failed = any(
            row.get("type") == "hook_status"
            and row.get("hook") == "Java runtime"
            and row.get("status") == "failed"
            for row in self.hook_status
        )
        effective = java_started or bool(self.device_reads) or bool(self.http_events)
        summary = {
            "meta": meta,
            "counts": dict(self.counts),
            "hook_status_total": len(self.hook_status),
            "device_read_total": len(self.device_reads),
            "http_event_total": len(self.http_events),
            "env_hit_total": len(self.env_hits),
            "risk_hit_total": len(self.risk_hits),
            "effective": effective,
            "invalid_reason": "" if effective else ("java_runtime_unavailable" if java_failed else "no_app_layer_events"),
            "events_jsonl": str(self.events_path),
        }
        (self.out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (self.out_dir / "hook_status.json").write_text(
            json.dumps(self.hook_status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (self.out_dir / "device_reads.json").write_text(
            json.dumps(self.device_reads[-2000:], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (self.out_dir / "http_events.json").write_text(
            json.dumps(self.http_events[-2000:], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (self.out_dir / "env_hits.json").write_text(
            json.dumps(self.env_hits[-2000:], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (self.out_dir / "risk_hits.json").write_text(
            json.dumps(self.risk_hits[-2000:], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        self.write_report(summary)

    def write_report(self, summary: dict[str, Any]) -> None:
        lines = [
            "# XHS App Layer Audit",
            "",
            "## Summary",
            "",
            f"- events: {sum(self.counts.values())}",
            f"- hooks: {summary['hook_status_total']}",
            f"- device reads: {summary['device_read_total']}",
            f"- http/native events: {summary['http_event_total']}",
            f"- environment hits: {summary['env_hit_total']}",
            f"- risk hits: {summary['risk_hit_total']}",
            "",
            "## Top Event Types",
            "",
        ]
        for key, count in self.counts.most_common(20):
            lines.append(f"- `{key}`: {count}")
        grouped: collections.Counter[str] = collections.Counter()
        for row in self.device_reads:
            event_type = str(row.get("type") or "device_read")
            category = str(row.get("category") or row.get("pathCategory") or "")
            if not category and event_type == "permission_check":
                args = row.get("args") or []
                category = str(args[0]) if isinstance(args, list) and args else "permission"
            if not category:
                category = "general"
            grouped[f"{event_type}:{category}"] += 1
        if grouped:
            lines.extend(["", "## Device Read Categories", ""])
            for key, count in grouped.most_common(40):
                lines.append(f"- `{key}`: {count}")
        failed_hooks = [
            row for row in self.hook_status
            if str(row.get("status")) not in {"ok", "wait"}
        ]
        if failed_hooks:
            lines.extend(["", "## Hook Warnings", ""])
            for row in failed_hooks[-40:]:
                lines.append(f"- `{row.get('hook')}` status={row.get('status')} error={row.get('error', '')}")
        lines.extend(["", "## Device Read Samples", ""])
        for row in self.device_reads[-80:]:
            method = f"{row.get('className', '')}.{row.get('method', '')}".strip(".")
            args = row.get("args", "")
            ret = row.get("returnValue", "")
            lines.append(f"- `{row.get('type')}` `{method}` args={args} return={ret}")
        lines.extend(["", "## HTTP Samples", ""])
        for row in self.http_events[-80:]:
            label = row.get("type")
            url = row.get("url", "")
            code = row.get("code", "")
            method = row.get("method", "")
            sample = mask_text(row.get("body") or row.get("data") or "", reveal=self.reveal).replace("\n", "\\n")[:240]
            lines.append(f"- `{label}` {method} {url} code={code} sample={sample}")
        lines.extend(["", "## Risk Hits", ""])
        if not self.risk_hits:
            lines.append("- none")
        else:
            for row in self.risk_hits[-80:]:
                lines.append(f"- {json.dumps(row, ensure_ascii=False)[:600]}")
        lines.append("")
        (self.out_dir / "analysis_report.md").write_text("\n".join(lines), encoding="utf-8")


def make_out_dir(root: Path, label: str) -> Path:
    out = root / f"{label}_{ts_label()}"
    out.mkdir(parents=True, exist_ok=True)
    return out


def pidof(serial: str, package: str) -> list[int]:
    result = adb_shell(serial, f"pidof {package} 2>/dev/null || true", timeout=10)
    pids: list[int] = []
    for token in result.stdout.split():
        try:
            pids.append(int(token))
        except ValueError:
            pass
    return pids


def connect_frida(host: str):
    try:
        import frida  # type: ignore
    except Exception as exc:
        raise SystemExit(f"Python frida module is not available: {exc}") from exc
    manager = frida.get_device_manager()
    return manager.add_remote_device(host)


def frida_port(host: str) -> int:
    if "://" in host:
        parsed = urlparse(host)
        if parsed.port:
            return int(parsed.port)
    if ":" in host:
        try:
            return int(host.rsplit(":", 1)[1])
        except ValueError:
            pass
    return 27042


def build_script(options: dict[str, Any]) -> str:
    return FRIDA_SCRIPT.replace("__OPTIONS__", json.dumps(options, ensure_ascii=False))


def frida_process_name(device: Any, pid: int) -> str:
    try:
        for process in device.enumerate_processes():
            if int(process.pid) == int(pid):
                return str(process.name)
    except Exception:
        pass
    return ""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", required=True)
    parser.add_argument("--package", default=DEFAULT_PACKAGE)
    parser.add_argument("--frida-host", default="127.0.0.1:27042")
    parser.add_argument("--label", default="slot3_app_layer")
    parser.add_argument("--out-root", default=str(DEFAULT_OUT_ROOT))
    parser.add_argument("--duration", type=int, default=300)
    parser.add_argument("--spawn", action="store_true", help="Spawn the app instead of attaching to an existing process")
    parser.add_argument("--start-app", action="store_true", help="Launch app with monkey before attach")
    parser.add_argument("--capture-bodies", action="store_true", help="Capture small OkHttp bodies")
    parser.add_argument("--native-tls", action="store_true", help="Also sample native SSL_read/SSL_write plaintext snippets")
    parser.add_argument("--max-body", type=int, default=8192)
    parser.add_argument("--reveal", action="store_true", help="Do not redact sensitive values in output")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    ensure_adb(args.serial)
    port = frida_port(args.frida_host)
    run(["adb", "forward", "--remove", f"tcp:{port}"], timeout=10)
    adb(args.serial, "forward", f"tcp:{port}", f"tcp:{port}", timeout=10, check=True)

    out_root = Path(args.out_root)
    if not out_root.is_absolute():
        out_root = Path.cwd() / out_root
    out_dir = make_out_dir(out_root, args.label)
    collector = Collector(out_dir, reveal=args.reveal)

    meta = {
        "serial": args.serial,
        "package": args.package,
        "frida_host": args.frida_host,
        "frida_port": port,
        "duration": args.duration,
        "capture_bodies": args.capture_bodies,
        "native_tls": args.native_tls,
        "max_body": args.max_body,
        "out_dir": str(out_dir),
        "started_at": datetime.now().isoformat(timespec="seconds"),
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def on_message(message: dict[str, Any], data: bytes | None) -> None:
        if message.get("type") == "send":
            payload = message.get("payload")
            if isinstance(payload, dict):
                collector.record(payload)
            else:
                collector.record({"type": "send", "payload": str(payload)})
        else:
            collector.record({"type": "frida_message", "message": message})

    session = None
    script = None
    spawned_pid: int | None = None
    attached_pid: int | None = None
    stopped = False

    def request_stop(signum: int, frame: Any) -> None:
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    try:
        device = connect_frida(args.frida_host)
        if args.start_app:
            adb_shell(args.serial, f"monkey -p {args.package} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1", timeout=10)
            time.sleep(2)

        if args.spawn:
            spawned_pid = device.spawn([args.package])
            attached_pid = spawned_pid
            session = device.attach(spawned_pid)
        else:
            pids = pidof(args.serial, args.package)
            if not pids:
                adb_shell(args.serial, f"monkey -p {args.package} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1", timeout=10)
                time.sleep(2)
                pids = pidof(args.serial, args.package)
            if not pids:
                raise SystemExit(f"could not find running process for {args.package}")
            attached_pid = pids[0]
            session = device.attach(attached_pid)

        if attached_pid is not None:
            meta["attached_pid"] = attached_pid
            meta["frida_process_name"] = frida_process_name(device, attached_pid)
            (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        options = {
            "packageName": args.package,
            "captureBodies": args.capture_bodies,
            "nativeTls": args.native_tls,
            "maxBody": args.max_body,
        }
        script = session.create_script(build_script(options))
        script.on("message", on_message)
        script.load()
        if spawned_pid is not None:
            device.resume(spawned_pid)

        print(str(out_dir))
        deadline = time.monotonic() + max(1, args.duration)
        while not stopped and time.monotonic() < deadline:
            time.sleep(0.5)
    finally:
        try:
            if script is not None:
                script.unload()
        except Exception:
            pass
        try:
            if session is not None:
                session.detach()
        except Exception:
            pass
        meta["finished_at"] = datetime.now().isoformat(timespec="seconds")
        collector.write_outputs(meta)
        collector.close()
        print(f"wrote {out_dir}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
