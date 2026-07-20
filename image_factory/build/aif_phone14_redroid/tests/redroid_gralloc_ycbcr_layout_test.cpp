#include <cassert>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>

namespace {

constexpr int kProtected = 0x4000;
constexpr int kSoftwareReadMask = 0x0f;
constexpr int kSoftwareWriteMask = 0xf0;
constexpr int kSoftwareWriteOften = 0x30;

struct Layout {
    size_t yStride;
    size_t chromaStride;
    size_t yOffset;
    size_t crOffset;
    size_t cbOffset;
    size_t size;
};

bool CheckedAlign(size_t value, size_t alignment, size_t* result) {
    if (alignment == 0 || value > std::numeric_limits<size_t>::max() -
                                          (alignment - 1)) {
        return false;
    }
    *result = ((value + alignment - 1) / alignment) * alignment;
    return true;
}

bool CheckedMultiply(size_t left, size_t right, size_t* result) {
    if (left != 0 && right > std::numeric_limits<size_t>::max() / left) {
        return false;
    }
    *result = left * right;
    return true;
}

bool CheckedAdd(size_t left, size_t right, size_t* result) {
    if (right > std::numeric_limits<size_t>::max() - left) {
        return false;
    }
    *result = left + right;
    return true;
}

std::optional<Layout> MakeLayout(int width, int height, int usage) {
    if (width <= 0 || height <= 0 || (width & 1) != 0 ||
        (height & 1) != 0 || (usage & kProtected) != 0) {
        return std::nullopt;
    }
    size_t yStride = 0;
    size_t chromaStride = 0;
    size_t yPlaneSize = 0;
    size_t chromaPlaneSize = 0;
    size_t bothChromaPlanes = 0;
    size_t size = 0;
    if (!CheckedAlign(static_cast<size_t>(width), 16, &yStride) ||
        !CheckedAlign(yStride / 2, 16, &chromaStride) ||
        !CheckedMultiply(yStride, static_cast<size_t>(height), &yPlaneSize) ||
        !CheckedMultiply(chromaStride, static_cast<size_t>(height / 2),
                         &chromaPlaneSize) ||
        !CheckedMultiply(chromaPlaneSize, 2, &bothChromaPlanes) ||
        !CheckedAdd(yPlaneSize, bothChromaPlanes, &size) ||
        size > static_cast<size_t>(std::numeric_limits<int>::max())) {
        return std::nullopt;
    }
    return Layout{
            yStride,
            chromaStride,
            0,
            yPlaneSize,
            yPlaneSize + chromaPlaneSize,
            size,
    };
}

bool LockUsageAllowed(int allocatedUsage, int requestedUsage) {
    const int requestedCpuUsage =
            requestedUsage & (kSoftwareReadMask | kSoftwareWriteMask);
    return requestedCpuUsage != 0 &&
           (requestedCpuUsage & ~allocatedUsage) == 0 &&
           (allocatedUsage & kProtected) == 0;
}

struct NativeHandle {
    int version;
    int numFds;
    int numInts;
};

struct LegacyHandle : NativeHandle {
    int fd;
    int magic;
    int flags;
    int size;
    int offset;
    uint64_t base __attribute__((aligned(8)));
    int pid;
};

struct ExtendedHandle : LegacyHandle {
    int metadata[10];
};

int NumInts(size_t handleSize) {
    return static_cast<int>((handleSize - sizeof(NativeHandle)) / sizeof(int)) - 1;
}

}  // namespace

int main() {
    const auto fullHd = MakeLayout(1920, 1080, kSoftwareWriteOften);
    assert(fullHd);
    assert(fullHd->yStride == 1920);
    assert(fullHd->chromaStride == 960);
    assert(fullHd->yOffset == 0);
    assert(fullHd->crOffset == 2073600);
    assert(fullHd->cbOffset == 2592000);
    assert(fullHd->size == 3110400);

    const auto hd = MakeLayout(1280, 720, kSoftwareWriteOften);
    assert(hd);
    assert(hd->yStride == 1280);
    assert(hd->chromaStride == 640);
    assert(hd->size == 1382400);

    assert(!MakeLayout(1919, 1080, kSoftwareWriteOften));
    assert(!MakeLayout(1920, 1079, kSoftwareWriteOften));
    assert(!MakeLayout(0, 1080, kSoftwareWriteOften));
    assert(!MakeLayout(1920, 1080, kSoftwareWriteOften | kProtected));
    assert(!MakeLayout(std::numeric_limits<int>::max() - 1,
                       std::numeric_limits<int>::max() - 1,
                       kSoftwareWriteOften));

    assert(LockUsageAllowed(kSoftwareWriteOften, kSoftwareWriteOften));
    assert(!LockUsageAllowed(0, kSoftwareWriteOften));
    assert(!LockUsageAllowed(kSoftwareWriteOften, 0));
    assert(!LockUsageAllowed(kSoftwareWriteOften | kProtected,
                             kSoftwareWriteOften));

    assert(NumInts(sizeof(LegacyHandle)) == 8);
    assert(NumInts(sizeof(ExtendedHandle)) == 18);
    return 0;
}
