#!/usr/bin/env python3
"""Patch pinned ReDroid gralloc0 for flexible YUV420 allocation and mapping."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Callable


PROJECT = "vendor/redroid"
PINNED_COMMIT = "1686c1825c146891d06004e35e7c362b58d3f1bc"
PINNED_FILE_SHA256 = {
    "gralloc/gralloc.cpp": "5260125b1a4c427bd2e51b4fe0ae91f7a8cb7837d44d840ab298443a91cdf586",
    "gralloc/mapper.cpp": "c58d6d2cd094edab6dce4c03c7278df33c94566e349b351ea6457b19c55b847e",
    "gralloc/gralloc_priv.h": "41072abce5bbd23438e3f779b6e59e1aa2fc9bd215e971cb6e44e4aab33cca7c",
}

# Filled with hashes of the deterministic output from the pinned inputs. They
# make an already-patched persistent checkout distinguishable from an unknown
# local edit before prepare_cached_source restores Git HEAD.
PATCHED_FILE_SHA256 = {
    "gralloc/gralloc.cpp": "93422694c775e641da01c579c25ca159b8d42fdc3fa1b6bff67c557a992b0857",
    "gralloc/mapper.cpp": "9359016b7c434d47e3fdb027b7d98f9036b006feec8a4e95fa0e07a2d9200932",
    "gralloc/gralloc_priv.h": "00e86d0b99fe4ffe16d4e306d2169985b363beea50accf24e06eb6dec57277c3",
}

DECLARATION_MARKER = "/* AIF_REDROID_YCBCR_DECL_V1 */"
ALLOC_DECLARATION_MARKER = "/* AIF_REDROID_YCBCR_ALLOC_DECL_V1 */"
VERSION_MARKER = "/* AIF_REDROID_YCBCR_API_VERSION_V1 */"
MODULE_MARKER = "/* AIF_REDROID_YCBCR_MODULE_V1 */"
ALLOCATION_MARKER = "/* AIF_REDROID_YCBCR_ALLOC_V1 */"
MAPPER_MARKER = "/* AIF_REDROID_YCBCR_LOCK_V1 */"
GENERIC_LOCK_MARKER = "/* AIF_REDROID_YCBCR_GENERIC_LOCK_GUARD_V1 */"
HANDLE_MARKER = "/* AIF_REDROID_YCBCR_HANDLE_V1 */"
HANDLE_COMPAT_MARKER = "/* AIF_REDROID_YCBCR_LEGACY_HANDLE_COMPAT_V1 */"

DECLARATION_ANCHOR = """extern int gralloc_lock(gralloc_module_t const* module,
        buffer_handle_t handle, int usage,
        int l, int t, int w, int h,
        void** vaddr);
"""

ALLOC_DECLARATION_ANCHOR = """static int gralloc_alloc_buffer(alloc_device_t* dev,
        size_t size, int usage, buffer_handle_t* pHandle);
"""
ALLOC_DECLARATION_REPLACEMENT = """/* AIF_REDROID_YCBCR_ALLOC_DECL_V1 */
static int gralloc_alloc_buffer(alloc_device_t* dev,
        size_t size, int usage, int width, int height, int format,
        int stride, int chromaStride, int yOffset, int cbOffset,
        int crOffset, int chromaStep, buffer_handle_t* pHandle);
"""
DECLARATION_REPLACEMENT = DECLARATION_ANCHOR + """
/* AIF_REDROID_YCBCR_DECL_V1 */
extern int gralloc_lock_ycbcr(gralloc_module_t const* module,
        buffer_handle_t handle, int usage,
        int l, int t, int w, int h,
        struct android_ycbcr* ycbcr);
"""

VERSION_ANCHOR = """            .version_major = 1,
            .version_minor = 0,
"""
VERSION_REPLACEMENT = """            /* AIF_REDROID_YCBCR_API_VERSION_V1 */
            .module_api_version = GRALLOC_MODULE_API_VERSION_0_2,
            .hal_api_version = 0,
"""

MODULE_ANCHOR = """        .lock = gralloc_lock,
        .unlock = gralloc_unlock,
"""
MODULE_REPLACEMENT = """        .lock = gralloc_lock,
        .unlock = gralloc_unlock,
        /* AIF_REDROID_YCBCR_MODULE_V1 */
        .lock_ycbcr = gralloc_lock_ycbcr,
"""

BUFFER_FUNCTION_START = """static int gralloc_alloc_buffer(alloc_device_t* dev,
        size_t size, int /*usage*/, buffer_handle_t* pHandle)
{
"""
BUFFER_FUNCTION_END = """    return err;
}

/*****************************************************************************/

inline size_t align(size_t value, size_t alignment)
"""
BUFFER_FUNCTION_REPLACEMENT = """static int gralloc_alloc_buffer(alloc_device_t* dev,
        size_t size, int usage, int width, int height, int format,
        int stride, int chromaStride, int yOffset, int cbOffset,
        int crOffset, int chromaStep, buffer_handle_t* pHandle)
{
    if (size == 0 || size > INT_MAX) {
        return -EINVAL;
    }

    int err = 0;
    int fd = ashmem_create_region("gralloc-buffer", roundUpToPageSize(size));
    if (fd < 0) {
        ALOGE("couldn't create ashmem (%s)", strerror(errno));
        return -errno;
    }

    private_handle_t* hnd = new private_handle_t(
            fd, static_cast<int>(size), 0, width, height, format, stride,
            usage, chromaStride, yOffset, cbOffset, crOffset, chromaStep);
    gralloc_module_t* module = reinterpret_cast<gralloc_module_t*>(
            dev->common.module);
    err = mapBuffer(module, hnd);
    if (err == 0) {
        *pHandle = hnd;
    } else {
        close(fd);
        delete hnd;
    }

    ALOGE_IF(err, "gralloc failed err=%s", strerror(-err));
    return err;
}

/*****************************************************************************/

inline size_t align(size_t value, size_t alignment)
"""

ALLOCATION_REGION_START = """inline size_t align(size_t value, size_t alignment)
{
"""
ALLOCATION_REGION_END = """static int gralloc_free(alloc_device_t* dev,
"""
ALLOCATION_REPLACEMENT = """/* AIF_REDROID_YCBCR_ALLOC_V1 */
static bool checkedAlign(size_t value, size_t alignment, size_t* result)
{
    if (alignment == 0 || value > SIZE_MAX - (alignment - 1)) {
        return false;
    }
    *result = ((value + alignment - 1) / alignment) * alignment;
    return true;
}

static bool checkedMultiply(size_t left, size_t right, size_t* result)
{
    if (left != 0 && right > SIZE_MAX / left) {
        return false;
    }
    *result = left * right;
    return true;
}

static bool checkedAdd(size_t left, size_t right, size_t* result)
{
    if (right > SIZE_MAX - left) {
        return false;
    }
    *result = left + right;
    return true;
}

static int gralloc_alloc(alloc_device_t* dev,
        int width, int height, int format, int usage,
        buffer_handle_t* pHandle, int* pStride)
{
    if (!pHandle || !pStride || width <= 0 || height <= 0) {
        return -EINVAL;
    }
    *pHandle = nullptr;

    size_t stride = 0;
    size_t size = 0;
    size_t chromaStride = 0;
    size_t cbOffset = 0;
    size_t crOffset = 0;
    int chromaStep = 0;
    if (format == HAL_PIXEL_FORMAT_YCBCR_420_888 ||
            format == HAL_PIXEL_FORMAT_YV12) {
        if ((usage & GRALLOC_USAGE_PROTECTED) != 0 ||
                (width & 1) != 0 || (height & 1) != 0 ||
                !checkedAlign(static_cast<size_t>(width), 16, &stride)) {
            return -EINVAL;
        }
        size_t yPlaneSize = 0;
        size_t chromaPlaneSize = 0;
        size_t bothChromaPlanes = 0;
        if (!checkedAlign(stride / 2, 16, &chromaStride) ||
                !checkedMultiply(stride, static_cast<size_t>(height), &yPlaneSize) ||
                !checkedMultiply(chromaStride, static_cast<size_t>(height / 2),
                                 &chromaPlaneSize) ||
                !checkedMultiply(chromaPlaneSize, 2, &bothChromaPlanes) ||
                !checkedAdd(yPlaneSize, bothChromaPlanes, &size)) {
            return -EINVAL;
        }
        crOffset = yPlaneSize;
        cbOffset = yPlaneSize + chromaPlaneSize;
        chromaStep = 1;
    } else {
        int bytesPerPixel = 0;
        switch (format) {
            case HAL_PIXEL_FORMAT_RGBA_FP16:
                bytesPerPixel = 8;
                break;
            case HAL_PIXEL_FORMAT_RGBA_8888:
            case HAL_PIXEL_FORMAT_RGBX_8888:
            case HAL_PIXEL_FORMAT_BGRA_8888:
                bytesPerPixel = 4;
                break;
            case HAL_PIXEL_FORMAT_RGB_888:
                bytesPerPixel = 3;
                break;
            case HAL_PIXEL_FORMAT_RGB_565:
            case HAL_PIXEL_FORMAT_RAW16:
                bytesPerPixel = 2;
                break;
            default:
                return -EINVAL;
        }

        size_t alignedHeight = 0;
        size_t pixelCount = 0;
        size_t pixelBytes = 0;
        if (!checkedAlign(static_cast<size_t>(width), 2, &stride) ||
                !checkedAlign(static_cast<size_t>(height), 2, &alignedHeight) ||
                !checkedMultiply(alignedHeight, stride, &pixelCount) ||
                !checkedMultiply(pixelCount, static_cast<size_t>(bytesPerPixel),
                                 &pixelBytes) ||
                !checkedAdd(pixelBytes, 4, &size)) {
            return -EINVAL;
        }
    }

    if (stride > INT_MAX || size > INT_MAX || chromaStride > INT_MAX ||
            cbOffset > INT_MAX || crOffset > INT_MAX) {
        return -EINVAL;
    }
    const int err = gralloc_alloc_buffer(
            dev, size, usage, width, height, format,
            static_cast<int>(stride), static_cast<int>(chromaStride), 0,
            static_cast<int>(cbOffset), static_cast<int>(crOffset),
            chromaStep, pHandle);
    if (err < 0) {
        return err;
    }

    *pStride = format == HAL_PIXEL_FORMAT_YCBCR_420_888
            ? 0 : static_cast<int>(stride);
    return 0;
}

static int gralloc_free(alloc_device_t* dev,
"""

HANDLE_FIELDS_ANCHOR = """    uint64_t base __attribute__((aligned(8)));
    int     pid;
"""
HANDLE_FIELDS_REPLACEMENT = """    uint64_t base __attribute__((aligned(8)));
    int     pid;

    /* AIF_REDROID_YCBCR_HANDLE_V1 */
    int     width;
    int     height;
    int     format;
    int     stride;
    int     usage;
    int     chromaStride;
    int     yOffset;
    int     cbOffset;
    int     crOffset;
    int     chromaStep;
"""

HANDLE_CONSTRUCTOR_ANCHOR = """    private_handle_t(int fd, int size, int flags) :
        fd(fd), magic(sMagic), flags(flags), size(size), offset(0),
        base(0), pid(getpid())
"""
HANDLE_CONSTRUCTOR_REPLACEMENT = """    private_handle_t(int fd, int size, int flags, int width = 0,
            int height = 0, int format = 0, int stride = 0, int usage = 0,
            int chromaStride = 0, int yOffset = 0, int cbOffset = 0,
            int crOffset = 0, int chromaStep = 0) :
        fd(fd), magic(sMagic), flags(flags), size(size), offset(0),
        base(0), pid(getpid()), width(width), height(height), format(format),
        stride(stride), usage(usage), chromaStride(chromaStride),
        yOffset(yOffset), cbOffset(cbOffset), crOffset(crOffset),
        chromaStep(chromaStep)
"""

HANDLE_VALIDATION_ANCHOR = """    static const int sNumFds = 1;
    static const int sMagic = 0x3141592;
"""
HANDLE_VALIDATION_REPLACEMENT = """    static const int sNumFds = 1;
    static const int sMagic = 0x3141592;
    /* AIF_REDROID_YCBCR_LEGACY_HANDLE_COMPAT_V1 */
    static const int sLegacyNumInts = 8;

    static inline bool hasExtendedMetadata(const native_handle* h) {
        return h != nullptr && h->numInts == sNumInts();
    }
"""

HANDLE_VALIDATE_BODY_ANCHOR = """        if (!h || h->version != sizeof(native_handle) ||
                h->numInts != sNumInts() || h->numFds != sNumFds ||
                hnd->magic != sMagic)
"""
HANDLE_VALIDATE_BODY_REPLACEMENT = """        if (!h || h->version != sizeof(native_handle) ||
                (h->numInts != sNumInts() && h->numInts != sLegacyNumInts) ||
                h->numFds != sNumFds || hnd->magic != sMagic)
"""

MAPPER_INSERT_ANCHOR = """int gralloc_unlock(gralloc_module_t const* /*module*/,
        buffer_handle_t handle)
"""

GENERIC_LOCK_ANCHOR = """    private_handle_t* hnd = (private_handle_t*)handle;
    *vaddr = (void*)hnd->base;
    return 0;
}
"""
GENERIC_LOCK_REPLACEMENT = """    private_handle_t* hnd = (private_handle_t*)handle;
    /* AIF_REDROID_YCBCR_GENERIC_LOCK_GUARD_V1 */
    if (private_handle_t::hasExtendedMetadata(handle) &&
            hnd->format == HAL_PIXEL_FORMAT_YCBCR_420_888) {
        return -EINVAL;
    }
    *vaddr = (void*)hnd->base;
    return 0;
}
"""
MAPPER_INSERT_REPLACEMENT = """/* AIF_REDROID_YCBCR_LOCK_V1 */
int gralloc_lock_ycbcr(gralloc_module_t const* /*module*/,
        buffer_handle_t handle, int usage,
        int l, int t, int w, int h,
        struct android_ycbcr* ycbcr)
{
    if (!ycbcr || private_handle_t::validate(handle) < 0) {
        return -EINVAL;
    }

    if (!private_handle_t::hasExtendedMetadata(handle)) {
        // Old handles remain valid for lock/unlock/free, but they do not carry
        // enough plane metadata to be interpreted safely as flexible YUV.
        return -EINVAL;
    }

    private_handle_t* hnd = reinterpret_cast<private_handle_t*>(handle);
    const int requestedCpuUsage =
            usage & (GRALLOC_USAGE_SW_READ_MASK | GRALLOC_USAGE_SW_WRITE_MASK);
    if (requestedCpuUsage == 0 ||
            (requestedCpuUsage & ~hnd->usage) != 0 ||
            (hnd->usage & GRALLOC_USAGE_PROTECTED) != 0 ||
            (hnd->format != HAL_PIXEL_FORMAT_YCBCR_420_888 &&
            hnd->format != HAL_PIXEL_FORMAT_YV12) ||
            hnd->base == 0 || hnd->width <= 0 || hnd->height <= 0 ||
            hnd->stride < hnd->width || hnd->chromaStride <= 0 ||
            hnd->yOffset < 0 || hnd->cbOffset < 0 || hnd->crOffset < 0 ||
            hnd->chromaStep != 1 || hnd->size <= 0 ||
            l < 0 || t < 0 || w <= 0 || h <= 0 ||
            l > hnd->width || w > hnd->width - l ||
            t > hnd->height || h > hnd->height - t ||
            ((l | t | w | h) & 1) != 0) {
        return -EINVAL;
    }

    const size_t yStride = static_cast<size_t>(hnd->stride);
    const size_t chromaStride = static_cast<size_t>(hnd->chromaStride);
    const size_t allocationSize = static_cast<size_t>(hnd->size);
    if (static_cast<size_t>(hnd->height) > SIZE_MAX / yStride) {
        return -EINVAL;
    }
    const size_t yPlaneSize = yStride * static_cast<size_t>(hnd->height);
    if (static_cast<size_t>(hnd->height / 2) > SIZE_MAX / chromaStride) {
        return -EINVAL;
    }
    const size_t chromaPlaneSize =
            chromaStride * static_cast<size_t>(hnd->height / 2);
    const size_t yOffset = static_cast<size_t>(hnd->yOffset);
    const size_t cbOffset = static_cast<size_t>(hnd->cbOffset);
    const size_t crOffset = static_cast<size_t>(hnd->crOffset);
    if (yOffset > SIZE_MAX - yPlaneSize ||
            cbOffset > SIZE_MAX - chromaPlaneSize ||
            crOffset > SIZE_MAX - chromaPlaneSize ||
            yOffset + yPlaneSize > allocationSize ||
            cbOffset + chromaPlaneSize > allocationSize ||
            crOffset + chromaPlaneSize > allocationSize ||
            crOffset != yOffset + yPlaneSize ||
            cbOffset != crOffset + chromaPlaneSize) {
        return -EINVAL;
    }

    uint8_t* base = reinterpret_cast<uint8_t*>(hnd->base);
    memset(ycbcr, 0, sizeof(*ycbcr));
    ycbcr->y = base + yOffset;
    ycbcr->cb = base + cbOffset;
    ycbcr->cr = base + crOffset;
    ycbcr->ystride = yStride;
    ycbcr->cstride = chromaStride;
    ycbcr->chroma_step = 1;
    return 0;
}

int gralloc_unlock(gralloc_module_t const* /*module*/,
        buffer_handle_t handle)
"""


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def atomic_write(path: Path, value: str) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def replace_once(source: str, anchor: str, replacement: str, description: str) -> str:
    if source.count(anchor) != 1:
        raise ValueError(f"pinned {description} anchor is missing or ambiguous")
    return source.replace(anchor, replacement, 1)


def replace_region(
    source: str, start: str, end: str, replacement: str, description: str
) -> str:
    if source.count(start) != 1 or source.count(end) != 1:
        raise ValueError(f"pinned {description} region is missing or ambiguous")
    begin = source.index(start)
    finish = source.index(end, begin)
    return source[:begin] + replacement + source[finish + len(end) :]


def patch_transforms(
    source: str,
    transforms: tuple[tuple[str, str, str, str], ...],
) -> tuple[str, str]:
    updated = source
    changed = False
    for marker, anchor, replacement, description in transforms:
        if marker in updated:
            if updated.count(marker) != 1 or updated.count(replacement) != 1:
                raise ValueError(f"AIF {description} marker is incomplete or duplicated")
            continue
        updated = replace_once(updated, anchor, replacement, description)
        changed = True
    return updated, "patched" if changed else "already_patched"


def patch_gralloc_cpp(source: str) -> tuple[str, str]:
    updated, declaration_action = patch_transforms(
        source,
        (
            (
                ALLOC_DECLARATION_MARKER,
                ALLOC_DECLARATION_ANCHOR,
                ALLOC_DECLARATION_REPLACEMENT,
                "YUV allocation declaration",
            ),
            (
                DECLARATION_MARKER,
                DECLARATION_ANCHOR,
                DECLARATION_REPLACEMENT,
                "YUV declaration",
            ),
            (
                VERSION_MARKER,
                VERSION_ANCHOR,
                VERSION_REPLACEMENT,
                "gralloc API version",
            ),
            (MODULE_MARKER, MODULE_ANCHOR, MODULE_REPLACEMENT, "YUV module hook"),
        ),
    )
    if ALLOCATION_MARKER in updated:
        if updated.count(ALLOCATION_MARKER) != 1:
            raise ValueError("AIF YUV allocation marker is incomplete or duplicated")
        allocation_action = "already_patched"
    else:
        updated = replace_region(
            updated,
            BUFFER_FUNCTION_START,
            BUFFER_FUNCTION_END,
            BUFFER_FUNCTION_REPLACEMENT,
            "buffer allocation",
        )
        updated = replace_region(
            updated,
            ALLOCATION_REGION_START,
            ALLOCATION_REGION_END,
            ALLOCATION_REPLACEMENT,
            "format allocation",
        )
        allocation_action = "patched"
    action = (
        "patched"
        if "patched" in (declaration_action, allocation_action)
        else "already_patched"
    )
    return updated, action


def patch_mapper_cpp(source: str) -> tuple[str, str]:
    return patch_transforms(
        source,
        (
            (
                GENERIC_LOCK_MARKER,
                GENERIC_LOCK_ANCHOR,
                GENERIC_LOCK_REPLACEMENT,
                "generic YUV lock guard",
            ),
            (MAPPER_MARKER, MAPPER_INSERT_ANCHOR, MAPPER_INSERT_REPLACEMENT, "YUV lock"),
        ),
    )


def patch_gralloc_priv(source: str) -> tuple[str, str]:
    return patch_transforms(
        source,
        (
            (
                HANDLE_MARKER,
                HANDLE_FIELDS_ANCHOR,
                HANDLE_FIELDS_REPLACEMENT,
                "YUV handle fields",
            ),
            (
                HANDLE_COMPAT_MARKER,
                HANDLE_VALIDATION_ANCHOR,
                HANDLE_VALIDATION_REPLACEMENT,
                "legacy handle compatibility",
            ),
            (
                "h->numInts != sNumInts() && h->numInts != sLegacyNumInts",
                HANDLE_VALIDATE_BODY_ANCHOR,
                HANDLE_VALIDATE_BODY_REPLACEMENT,
                "legacy handle validation",
            ),
            (
                "int height = 0, int format = 0, int stride = 0",
                HANDLE_CONSTRUCTOR_ANCHOR,
                HANDLE_CONSTRUCTOR_REPLACEMENT,
                "YUV handle constructor",
            ),
        ),
    )


PATCHERS: dict[str, Callable[[str], tuple[str, str]]] = {
    "gralloc/gralloc.cpp": patch_gralloc_cpp,
    "gralloc/mapper.cpp": patch_mapper_cpp,
    "gralloc/gralloc_priv.h": patch_gralloc_priv,
}


def project_head(repository: Path) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repository), "rev-parse", "HEAD"], text=True
    ).strip()


def apply(aosp_root: Path, execute: bool) -> dict[str, object]:
    repository = aosp_root.resolve() / PROJECT
    if not (repository / ".git").exists():
        raise FileNotFoundError(f"pinned source project is missing: {repository}")
    observed_commit = project_head(repository)
    if observed_commit != PINNED_COMMIT:
        raise ValueError(
            f"vendor/redroid commit mismatch: expected {PINNED_COMMIT}, got {observed_commit}"
        )

    prepared: list[tuple[Path, str, str, str]] = []
    for relative, patcher in PATCHERS.items():
        path = repository / relative
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError(f"pinned gralloc source is missing: {path}")
        original = path.read_text(encoding="utf-8")
        original_hash = sha256(original)
        if original_hash not in (
            PINNED_FILE_SHA256[relative],
            PATCHED_FILE_SHA256[relative],
        ):
            raise ValueError(f"pinned gralloc source hash mismatch: {relative}")
        updated, action = patcher(original)
        if sha256(updated) != PATCHED_FILE_SHA256[relative]:
            raise ValueError(f"patched gralloc source hash mismatch: {relative}")
        prepared.append((path, original, updated, action))

    if execute:
        changed: list[tuple[Path, str]] = []
        try:
            for path, original, updated, action in prepared:
                if action == "patched":
                    atomic_write(path, updated)
                    changed.append((path, original))
        except Exception:
            for path, original in reversed(changed):
                atomic_write(path, original)
            raise

    return {
        "schema_version": "aif.redroid-gralloc-ycbcr-patch/v1",
        "mode": "apply" if execute else "check",
        "project": PROJECT,
        "project_commit": observed_commit,
        "layout": {
            "format": "HAL_PIXEL_FORMAT_YCBCR_420_888",
            "backing": "YV12-compatible planar 4:2:0",
            "y_stride_alignment_bytes": 16,
            "chroma_stride_alignment_bytes": 16,
            "chroma_step_bytes": 1,
        },
        "files": [
            {
                "path": path.relative_to(aosp_root.resolve()).as_posix(),
                "before_sha256": sha256(original),
                "after_sha256": sha256(updated),
                "action": action if execute else (
                    "would_patch" if action == "patched" else action
                ),
            }
            for path, original, updated, action in prepared
        ],
        "source_result": "Passed",
        "source_status": "Confirmed",
        "component_build_result": "NotRun",
        "component_build_status": "Unknown",
        "runtime_allocate_lock_result": "NotRun",
        "runtime_allocate_lock_status": "Unknown",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aosp-root", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = apply(args.aosp_root, args.apply)
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(rendered)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
