from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, List, Optional, Sequence

from loguru import logger

from app.config import get_settings
from app.services.fivesim_api import FiveSimClient
from app.services.grizzly_sms_api import GrizzlySMSClient

SMS_PROVIDER_GRIZZLY = 'grizzly_sms'
SMS_PROVIDER_FIVESIM = 'fivesim'

_PROVIDER_ALIASES = {
    'grizzly_sms': 'grizzly_sms',
    'grizzlysms': 'grizzly_sms',
    'grizzly': 'grizzly_sms',
    'gsm': 'grizzly_sms',
    'fivesim': 'fivesim',
    '5sim': 'fivesim',
    'five_sim': 'fivesim',
}

_COUNTRY_ALIASES = {
    '+1': 'unitedstates',
    '1': 'unitedstates',
    'unitedstates': 'unitedstates',
    'unitedstate': 'unitedstates',
    'unitedstatesofamerica': 'unitedstates',
    'united-states': 'unitedstates',
    'usa': 'unitedstates',
    'us': 'unitedstates',
    'america': 'unitedstates',
    '+61': 'australia',
    '61': 'australia',
    'australia': 'australia',
    'au': 'australia',
    '+31': 'netherlands',
    '31': 'netherlands',
    'netherlands': 'netherlands',
    'nl': 'netherlands',
    '+44': 'england',
    '44': 'england',
    'england': 'england',
    'uk': 'england',
    'unitedkingdom': 'england',
    'greatbritain': 'england',
    '+351': 'portugal',
    '351': 'portugal',
    'portugal': 'portugal',
    'pt': 'portugal',
    '+212': 'morocco',
    '212': 'morocco',
    'morocco': 'morocco',
    'ma': 'morocco',
    '+33': 'france',
    '33': 'france',
    'france': 'france',
    'fr': 'france',
}

_COUNTRY_LABELS = {
    'unitedstates': '美国',
    'australia': '澳大利亚',
    'netherlands': '荷兰',
    'england': '英国',
    'portugal': '葡萄牙',
    'france': '法国',
    'morocco': '摩洛哥',
}

_COUNTRY_PRIORITY = ['netherlands', 'england', 'australia', 'portugal', 'france', 'morocco', 'unitedstates']
_GRIZZLY_CATALOG_COUNTRIES = ['netherlands', 'england', 'australia', 'portugal', 'france', 'morocco', 'unitedstates']
_FIVESIM_COUNTRY_ALIASES = {
    'unitedstates': ['usa', 'unitedstates'],
    'australia': ['australia'],
    'netherlands': ['netherlands'],
    'england': ['england', 'unitedkingdom'],
    'portugal': ['portugal'],
    'morocco': ['morocco'],
    'france': ['france'],
}

_FIVESIM_XHS_FALLBACK_ITEMS: List[Dict[str, Any]] = [
    {
        'country': 'unitedstates',
        'country_label': '美国',
        'country_slug': 'usa',
        'best_operator': 'virtual51',
        'best_operator_label': 'Virtual51',
        'price': 0.041,
        'count': None,
        'rate': None,
        'operators': [
            {
                'operator': 'virtual51',
                'operator_label': 'Virtual51',
                'price': 0.041,
                'count': None,
                'rate': None,
                'is_recommended': True,
            }
        ],
    },
    {'country': 'netherlands', 'country_label': '荷兰', 'country_slug': 'netherlands', 'best_operator': 'any', 'best_operator_label': '自动匹配', 'price': None, 'count': None, 'rate': None, 'operators': []},
    {'country': 'england', 'country_label': '英国', 'country_slug': 'england', 'best_operator': 'any', 'best_operator_label': '自动匹配', 'price': None, 'count': None, 'rate': None, 'operators': []},
    {'country': 'australia', 'country_label': '澳大利亚', 'country_slug': 'australia', 'best_operator': 'any', 'best_operator_label': '自动匹配', 'price': None, 'count': None, 'rate': None, 'operators': []},
    {'country': 'portugal', 'country_label': '葡萄牙', 'country_slug': 'portugal', 'best_operator': 'any', 'best_operator_label': '自动匹配', 'price': None, 'count': None, 'rate': None, 'operators': []},
    {'country': 'france', 'country_label': '法国', 'country_slug': 'france', 'best_operator': 'any', 'best_operator_label': '自动匹配', 'price': None, 'count': None, 'rate': None, 'operators': []},
    {'country': 'morocco', 'country_label': '摩洛哥', 'country_slug': 'morocco', 'best_operator': 'any', 'best_operator_label': '自动匹配', 'price': None, 'count': None, 'rate': None, 'operators': []},
]

_FIVESIM_CATALOG_CACHE: Dict[str, Any] = {
    'fetched_at': 0.0,
    'payload': None,
}


def _is_fivesim_terminal_error(message: Any) -> bool:
    text = str(message or '').strip().lower()
    if not text:
        return False
    markers = (
        'not enough user balance',
        'not enough balance',
        'insufficient balance',
        'insufficient funds',
        'bad key',
        'bad token',
        'invalid api key',
        'invalid token',
        'access denied',
    )
    return any(marker in text for marker in markers)


def resolve_sms_provider(value: Optional[str]) -> str:
    key = str(value or SMS_PROVIDER_GRIZZLY).strip().lower().replace('-', '_').replace(' ', '_')
    return _PROVIDER_ALIASES.get(key, SMS_PROVIDER_GRIZZLY)


def sms_provider_label(provider: str) -> str:
    return {
        'grizzly_sms': 'GrizzlySMS',
        'fivesim': '5sim',
    }.get(resolve_sms_provider(provider), provider)



def normalize_xhs_sms_country(value: Optional[str], provider: Optional[str] = None) -> str:
    normalized_provider = resolve_sms_provider(provider)
    if normalized_provider == SMS_PROVIDER_FIVESIM:
        default_country = os.environ.get('FIVESIM_COUNTRY') or 'england'
    else:
        default_country = os.environ.get('GRIZZLYSMS_COUNTRY') or 'netherlands'

    key = str(value or default_country).strip().lower().replace(' ', '').replace('_', '').replace('-', '')
    alias_value = _COUNTRY_ALIASES.get(key)
    if alias_value:
        return alias_value
    if normalized_provider == SMS_PROVIDER_FIVESIM and key:
        return key
    return _COUNTRY_ALIASES.get(default_country, 'netherlands')


def sms_country_label(value: Optional[str]) -> str:
    raw = str(value or '').strip()
    if not raw:
        return '未设置'
    key = raw.lower().replace(' ', '').replace('_', '').replace('-', '')
    normalized = _COUNTRY_ALIASES.get(key, key)
    if normalized in _COUNTRY_LABELS:
        return _COUNTRY_LABELS[normalized]
    pretty = str(value or normalized).strip().replace('_', ' ').replace('-', ' ')
    return ''.join(part[:1].upper() + part[1:] if part else '' for part in pretty.split()) or raw


def sms_operator_label(value: Optional[str]) -> str:
    raw = str(value or '').strip()
    if not raw or raw.lower() == 'any':
        return '自动匹配'
    if raw.lower() == 'virtual51':
        return 'Virtual51'
    parts = [segment for segment in re.split(r'[_\-\s]+', raw) if segment]
    if not parts:
        return raw
    return ''.join(part[:1].upper() + part[1:] for part in parts)



def resolve_xhs_sms_country_candidates(
    preferred_country: Optional[str],
    explicit: Optional[Sequence[str]] = None,
    provider: Optional[str] = None,
) -> List[str]:
    values: List[str] = []
    preferred = normalize_xhs_sms_country(preferred_country, provider)
    values.append(preferred)
    for item in explicit or []:
        normalized = normalize_xhs_sms_country(item, provider)
        if normalized not in values:
            values.append(normalized)
    return values


def _country_priority_rank(country: str) -> int:
    try:
        return _COUNTRY_PRIORITY.index(country)
    except ValueError:
        return len(_COUNTRY_PRIORITY) + 10


def _as_float(value: Any) -> Optional[float]:
    try:
        if value in (None, ''):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> Optional[int]:
    try:
        if value in (None, ''):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _clone_catalog_items(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for item in items:
        cloned = dict(item)
        cloned['operators'] = [dict(operator) for operator in item.get('operators') or []]
        result.append(cloned)
    return result


def get_default_sms_catalog(provider: str) -> Dict[str, Any]:
    normalized = resolve_sms_provider(provider)
    if normalized == SMS_PROVIDER_FIVESIM:
        return {
            'provider': normalized,
            'product': 'redbook',
            'source': 'fallback',
            'refreshed_at': None,
            'items': _clone_catalog_items(_FIVESIM_XHS_FALLBACK_ITEMS),
        }
    return {
        'provider': normalized,
        'product': 'redbook',
        'source': 'static',
        'refreshed_at': None,
        'items': [
            {
                'country': country,
                'country_label': _COUNTRY_LABELS.get(country, country),
                'country_slug': country,
                'best_operator': 'any',
                'best_operator_label': '自动匹配',
                'price': None,
                'count': None,
                'rate': None,
                'operators': [],
            }
            for country in _GRIZZLY_CATALOG_COUNTRIES
        ],
    }


def _merge_fivesim_country_bucket(store: Dict[str, Any], item: Dict[str, Any]) -> None:
    existing = store.get(item['country'])
    if existing is None:
        store[item['country']] = item
        return

    existing_ops = {operator['operator']: operator for operator in existing.get('operators') or []}
    for operator in item.get('operators') or []:
        previous = existing_ops.get(operator['operator'])
        if previous is None:
            existing_ops[operator['operator']] = operator
            continue
        prev_count = previous.get('count') or 0
        new_count = operator.get('count') or 0
        prev_price = previous.get('price') if previous.get('price') is not None else float('inf')
        new_price = operator.get('price') if operator.get('price') is not None else float('inf')
        if new_count > prev_count or (new_count == prev_count and new_price < prev_price):
            existing_ops[operator['operator']] = operator

    operators = list(existing_ops.values())
    operators.sort(key=lambda current: (
        -int((current.get('count') or 0) > 0),
        current.get('price') if current.get('price') is not None else float('inf'),
        -(current.get('rate') or 0),
        current.get('operator') or '',
    ))
    best = operators[0] if operators else None
    existing['operators'] = operators
    if best:
        existing['best_operator'] = best.get('operator') or 'any'
        existing['best_operator_label'] = best.get('operator_label') or sms_operator_label(best.get('operator'))
        existing['price'] = best.get('price')
        existing['count'] = best.get('count')
        existing['rate'] = best.get('rate')


def fetch_fivesim_xhs_catalog(*, force_refresh: bool = False) -> Dict[str, Any]:
    cached = _FIVESIM_CATALOG_CACHE.get('payload')
    fetched_at = float(_FIVESIM_CATALOG_CACHE.get('fetched_at') or 0.0)
    if not force_refresh and cached and time.time() - fetched_at < 60:
        return cached

    fallback = get_default_sms_catalog(SMS_PROVIDER_FIVESIM)
    api_key = resolve_sms_api_key(SMS_PROVIDER_FIVESIM)
    client = FiveSimClient(api_key)
    try:
        merged: Dict[str, Any] = {}
        for normalized_country in _COUNTRY_PRIORITY:
            operators: Dict[str, Any] = {}
            for country_slug in _FIVESIM_COUNTRY_ALIASES.get(normalized_country, [normalized_country]):
                try:
                    price_payload = client.get_prices(country=country_slug, product='redbook')
                except Exception:
                    continue
                country_bucket = (price_payload or {}).get(country_slug) or (price_payload or {}).get(normalized_country) or {}
                product_bucket = (country_bucket or {}).get('redbook') or {}
                if product_bucket:
                    operators = product_bucket
                    break
            if not operators:
                continue
            operator_items: List[Dict[str, Any]] = []
            for raw_operator, info in operators.items():
                operator_items.append({
                    'operator': str(raw_operator or 'any').strip() or 'any',
                    'operator_label': sms_operator_label(raw_operator),
                    'price': _as_float((info or {}).get('cost') or (info or {}).get('price')),
                    'count': _as_int((info or {}).get('count')),
                    'rate': _as_float((info or {}).get('rate')),
                    'is_recommended': str(raw_operator or '').strip().lower() == 'virtual51' and normalized_country == 'unitedstates',
                })
            operator_items.sort(key=lambda current: (
                -int((current.get('count') or 0) > 0),
                current.get('price') if current.get('price') is not None else float('inf'),
                -(current.get('rate') or 0),
                current.get('operator') or '',
            ))
            best = operator_items[0] if operator_items else None
            _merge_fivesim_country_bucket(merged, {
                'country': normalized_country,
                'country_label': _COUNTRY_LABELS.get(normalized_country, sms_country_label(normalized_country)),
                'country_slug': _FIVESIM_COUNTRY_ALIASES.get(normalized_country, [normalized_country])[0],
                'best_operator': (best or {}).get('operator') or 'any',
                'best_operator_label': (best or {}).get('operator_label') or '自动匹配',
                'price': (best or {}).get('price'),
                'count': (best or {}).get('count'),
                'rate': (best or {}).get('rate'),
                'operators': operator_items,
            })

        items = list(merged.values())
        fallback_by_country = {item['country']: item for item in fallback['items']}
        for item in items:
            if item['country'] == 'unitedstates':
                fallback_us = fallback_by_country.get('unitedstates')
                operator_map = {operator['operator']: operator for operator in item.get('operators') or []}
                if fallback_us:
                    for operator in fallback_us.get('operators') or []:
                        operator_map.setdefault(operator['operator'], dict(operator))
                    item['operators'] = list(operator_map.values())
                    item['operators'].sort(key=lambda current: (
                        -int(bool(current.get('is_recommended'))),
                        -int((current.get('count') or 0) > 0),
                        current.get('price') if current.get('price') is not None else float('inf'),
                        current.get('operator') or '',
                    ))
                    best = item['operators'][0]
                    item['best_operator'] = best.get('operator') or 'any'
                    item['best_operator_label'] = best.get('operator_label') or sms_operator_label(best.get('operator'))
                    item['price'] = best.get('price')
                    item['count'] = best.get('count')
                    item['rate'] = best.get('rate')

        items.sort(key=lambda current: (
            _country_priority_rank(current.get('country') or ''),
            current.get('price') if current.get('price') is not None else float('inf'),
            current.get('country_label') or '',
        ))
        payload = {
            'provider': SMS_PROVIDER_FIVESIM,
            'product': 'redbook',
            'source': 'live',
            'refreshed_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
            'items': items or fallback['items'],
        }
        _FIVESIM_CATALOG_CACHE['fetched_at'] = time.time()
        _FIVESIM_CATALOG_CACHE['payload'] = payload
        return payload
    except Exception as exc:
        logger.warning(f'拉取 5sim 小红书国家目录失败，回退静态列表: {exc}')
        fallback['error'] = str(exc)
        _FIVESIM_CATALOG_CACHE['fetched_at'] = time.time()
        _FIVESIM_CATALOG_CACHE['payload'] = fallback
        return fallback
    finally:
        try:
            client.close()
        except Exception:
            pass


def get_xhs_sms_catalog(provider: str, *, force_refresh: bool = False) -> Dict[str, Any]:
    normalized = resolve_sms_provider(provider)
    if normalized == SMS_PROVIDER_FIVESIM:
        return fetch_fivesim_xhs_catalog(force_refresh=force_refresh)
    return get_default_sms_catalog(normalized)



def resolve_sms_api_key(provider: str, explicit_key: Optional[str] = None) -> str:
    if explicit_key:
        return explicit_key

    normalized = resolve_sms_provider(provider)
    settings = get_settings()
    if normalized == 'fivesim':
        return (
            os.environ.get('FIVESIM_API_KEY')
            or os.environ.get('SMS_API_KEY')
            or getattr(settings, 'FIVESIM_API_KEY', '')
            or ''
        )

    return (
        os.environ.get('GRIZZLYSMS_API_KEY')
        or os.environ.get('SMS_API_KEY')
        or getattr(settings, 'GRIZZLYSMS_API_KEY', '')
        or ''
    )


class _BaseSMSAdapter:
    provider: str = 'unknown'

    def mark_ready(self, order_id: Any) -> bool:
        return True

    def request_resend(self, order_id: Any) -> bool:
        return False

    def finish_order(self, order_id: Any) -> bool:
        return True

    def complete_order(self, order_id: Any) -> bool:
        return self.finish_order(order_id)

    def cancel_order(self, order_id: Any) -> bool:
        return True

    def close(self) -> None:  # pragma: no cover - compatibility hook
        pass


class GrizzlySMSAdapter(_BaseSMSAdapter):
    provider = 'grizzly_sms'

    def __init__(self, api_key: str):
        self.client = GrizzlySMSClient(api_key)

    def buy_best_number(
        self,
        *,
        preferred_country: Optional[str],
        country_candidates: Optional[Sequence[str]] = None,
        operator: str = 'any',
        product: str = 'redbook',
        service: Optional[Sequence[str] | str] = None,
        max_price: Optional[str] = None,
        provider_ids: Optional[Sequence[str]] = None,
        except_provider_ids: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        checked_countries: List[str] = []
        last_result: Dict[str, Any] = {'success': False, 'error': '暂无可用号码'}
        normalized_preferred = normalize_xhs_sms_country(preferred_country, self.provider)
        candidates: List[str] = [normalized_preferred]
        for item in country_candidates or []:
            normalized = normalize_xhs_sms_country(item, self.provider)
            if normalized not in candidates:
                candidates.append(normalized)

        if provider_ids or except_provider_ids or max_price:
            logger.info(
                'GrizzlySMS 取号将忽略 provider_ids/except_provider_ids/max_price 之外的高级筛选，仅保留国家与 service 优先级'
            )

        for country in candidates:
            checked_countries.append(country)
            result = self.client.buy_number(
                country=country,
                operator=operator,
                product=product,
                service=service,
            )
            if result.get('success'):
                result['selected_country'] = normalize_xhs_sms_country(country)
                result['checked_countries'] = checked_countries
                return result
            last_result = result
        last_result['checked_countries'] = checked_countries
        return last_result

    def buy_number(self, **kwargs):
        return self.buy_best_number(
            preferred_country=kwargs.get('country'),
            operator=kwargs.get('operator', 'any'),
            product=kwargs.get('product', 'redbook'),
            service=kwargs.get('service'),
            max_price=kwargs.get('max_price'),
            provider_ids=kwargs.get('provider_ids'),
            except_provider_ids=kwargs.get('except_provider_ids'),
        )

    def wait_for_sms(self, order_id: Any, timeout: int = 300, interval: int = 5):
        return self.client.wait_for_sms(order_id, timeout=timeout, interval=interval)

    def mark_ready(self, order_id: Any) -> bool:
        return self.client.mark_ready(order_id)

    def request_resend(self, order_id: Any) -> bool:
        return self.client.request_resend(order_id)

    def finish_order(self, order_id: Any) -> bool:
        return self.client.finish_order(order_id)

    def get_status(self, order_id: Any) -> Dict[str, Any]:
        return self.client.get_status(order_id)

    def cancel_order(self, order_id: Any) -> bool:
        return self.client.cancel_order(order_id)

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:
            pass


class FiveSimAdapter(_BaseSMSAdapter):
    provider = 'fivesim'

    def __init__(self, api_key: str):
        self.client = FiveSimClient(api_key)

    def _candidate_country_slugs(self, value: str) -> List[str]:
        normalized = normalize_xhs_sms_country(value)
        return list(_FIVESIM_COUNTRY_ALIASES.get(normalized, [normalized]))

    def buy_best_number(
        self,
        *,
        preferred_country: Optional[str],
        country_candidates: Optional[Sequence[str]] = None,
        operator: str = 'any',
        product: str = 'redbook',
        service: Optional[Sequence[str] | str] = None,
        max_price: Optional[str] = None,
        provider_ids: Optional[Sequence[str]] = None,
        except_provider_ids: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        checked_countries: List[str] = []
        last_result: Dict[str, Any] = {'success': False, 'error': '暂无可用号码'}
        candidates = resolve_xhs_sms_country_candidates(preferred_country, country_candidates, self.provider)

        if service or max_price or provider_ids or except_provider_ids:
            logger.info('5sim 适配层当前仅使用国家、运营商和产品参数，其他高级过滤已忽略')

        for country in candidates:
            normalized_country = normalize_xhs_sms_country(country, self.provider)
            for slug in self._candidate_country_slugs(normalized_country):
                checked_countries.append(f'{normalized_country}:{slug}')
                try:
                    result = self.client.buy_number(
                        country=slug,
                        operator=operator or 'any',
                        product='redbook',
                    )
                except Exception as exc:
                    last_result = {'success': False, 'error': str(exc), 'country': slug}
                    if _is_fivesim_terminal_error(exc):
                        last_result['checked_countries'] = checked_countries
                        return last_result
                    continue
                if result and result.get('id'):
                    return {
                        'success': True,
                        'id': result.get('id'),
                        'phone': result.get('phone') if str(result.get('phone') or '').startswith('+') else f"+{result.get('phone')}",
                        'operator': result.get('operator') or operator,
                        'product': result.get('product') or product,
                        'service': 'fivesim',
                        'selected_country': normalized_country,
                        'checked_countries': checked_countries,
                        'raw': result,
                    }
                last_result = {'success': False, 'error': '5sim 未返回可用订单', 'country': slug, 'raw': result}

        last_result['checked_countries'] = checked_countries
        return last_result

    def buy_number(self, **kwargs):
        return self.buy_best_number(
            preferred_country=kwargs.get('country'),
            operator=kwargs.get('operator', 'any'),
            product=kwargs.get('product', 'redbook'),
            service=kwargs.get('service'),
            max_price=kwargs.get('max_price'),
            provider_ids=kwargs.get('provider_ids'),
            except_provider_ids=kwargs.get('except_provider_ids'),
        )

    def wait_for_sms(self, order_id: Any, timeout: int = 300, interval: int = 5):
        return self.client.wait_for_sms(int(order_id), timeout=timeout, interval=interval)

    def finish_order(self, order_id: Any) -> bool:
        try:
            result = self.client.finish_order(int(order_id))
        except Exception:
            return False
        return bool(result)

    def cancel_order(self, order_id: Any) -> bool:
        try:
            result = self.client.cancel_order(int(order_id))
        except Exception:
            return False
        return bool(result)

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:
            pass



def build_sms_client(provider: str, api_key: str):
    normalized = resolve_sms_provider(provider)
    if normalized == SMS_PROVIDER_FIVESIM:
        return FiveSimAdapter(api_key)
    return GrizzlySMSAdapter(api_key)


def build_xhs_purchase_kwargs(provider: str, country: Optional[str], operator: Optional[str] = None) -> Dict[str, Any]:
    normalized_provider = resolve_sms_provider(provider)
    normalized_country = normalize_xhs_sms_country(country, normalized_provider)
    normalized_operator = str(operator or 'any').strip() or 'any'
    if normalized_provider == SMS_PROVIDER_FIVESIM:
        if normalized_operator.lower() == 'any':
            try:
                catalog = get_xhs_sms_catalog(SMS_PROVIDER_FIVESIM)
                for item in catalog.get('items') or []:
                    if normalize_xhs_sms_country(item.get('country'), SMS_PROVIDER_FIVESIM) != normalized_country:
                        continue
                    best_operator = str(item.get('best_operator') or '').strip()
                    if best_operator and best_operator.lower() != 'any':
                        normalized_operator = best_operator
                    break
            except Exception:
                pass
        return {
            'country': normalized_country,
            'operator': normalized_operator,
            'product': 'redbook',
        }
    return {
        'country': normalized_country,
        'operator': normalized_operator,
        'product': 'redbook',
        'service': ['qf', 'xgu'],
    }
