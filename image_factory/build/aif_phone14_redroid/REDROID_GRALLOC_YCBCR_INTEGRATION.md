# ReDroid format 35 gralloc integration

Status: source root cause and bounded patch are **Confirmed**. Android component
build and runtime allocation/lock are **NotRun / Unknown**.

The pinned `vendor/redroid@1686c1825c146891d06004e35e7c362b58d3f1bc`
gralloc0 implementation rejects `HAL_PIXEL_FORMAT_YCBCR_420_888` in
`gralloc_alloc` and leaves `gralloc_module_t.lock_ycbcr` null. This directly
matches the captured `GraphicBufferAllocator ... format 35 ... -EINVAL` error.
Mesa is not on the failing allocation path.

`patch_redroid_gralloc_ycbcr.py` adds a YV12-compatible planar allocation with
16-byte Y/chroma stride alignment, serializes the complete plane layout and
usage in the cross-process native handle, and implements `lock_ycbcr`. It
rejects protected memory, odd 4:2:0 dimensions, integer overflow, undeclared
CPU access and invalid lock regions. The original handle prefix is unchanged;
legacy handles keep ordinary lock/unlock/free compatibility but fail YUV-plane
locking because they have no trustworthy plane metadata.

The persistent checkout restore is wired through `prepare_cached_source.py`.
The main CNB workflow must still perform every step from
`gralloc_ycbcr_integration.json`: apply the patch, seal the three vendor files,
build `gralloc.redroid`, audit the selected rootfs module, then run a real
allocate/write/unlock/relock probe. No source test may promote Camera G10.

Switching to minigbm or `gralloc.gbm` is not the minimal fix. Those modules are
present in the old rootfs, but selecting one changes mapper/HWC/GPU handle
compatibility and would require a separate end-to-end graphics qualification.
