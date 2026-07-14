typedef unsigned long usize;
typedef long ssize;

struct timespec64 {
    long sec;
    long nsec;
};

enum {
    sys_openat = 56,
    sys_close = 57,
    sys_read = 63,
    sys_write = 64,
    sys_unshare = 97,
    sys_clock_gettime = 113,
    sys_execve = 221,
    sys_setns = 268,
    at_fdcwd = -100,
    clone_newtime = 0x80,
    clock_monotonic = 1,
    clock_boottime = 7,
};

static long syscall1(long nr, long a0) {
    register long x0 __asm__("x0") = a0;
    register long x8 __asm__("x8") = nr;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x8) : "memory");
    return x0;
}

static long syscall2(long nr, long a0, long a1) {
    register long x0 __asm__("x0") = a0;
    register long x1 __asm__("x1") = a1;
    register long x8 __asm__("x8") = nr;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x8) : "memory");
    return x0;
}

static long syscall3(long nr, long a0, long a1, long a2) {
    register long x0 __asm__("x0") = a0;
    register long x1 __asm__("x1") = a1;
    register long x2 __asm__("x2") = a2;
    register long x8 __asm__("x8") = nr;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory");
    return x0;
}

static long syscall4(long nr, long a0, long a1, long a2, long a3) {
    register long x0 __asm__("x0") = a0;
    register long x1 __asm__("x1") = a1;
    register long x2 __asm__("x2") = a2;
    register long x3 __asm__("x3") = a3;
    register long x8 __asm__("x8") = nr;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x3), "r"(x8) : "memory");
    return x0;
}

static usize text_len(const char *s) {
    usize n = 0;
    while (s[n]) n++;
    return n;
}

static void write_text(long fd, const char *s) {
    syscall3(sys_write, fd, (long)s, (long)text_len(s));
}

static char *append_text(char *out, const char *s) {
    while (*s) *out++ = *s++;
    return out;
}

static char *append_long(char *out, long value) {
    char reversed[32];
    usize count = 0;
    unsigned long magnitude;
    if (value < 0) {
        *out++ = '-';
        magnitude = (unsigned long)(-(value + 1)) + 1;
    } else {
        magnitude = (unsigned long)value;
    }
    do {
        reversed[count++] = (char)('0' + magnitude % 10);
        magnitude /= 10;
    } while (magnitude);
    while (count) *out++ = reversed[--count];
    return out;
}

static int clock_now(long clock_id, struct timespec64 *value) {
    return syscall2(sys_clock_gettime, clock_id, (long)value) < 0 ? -1 : 0;
}

static int offset_for_one_second(const struct timespec64 *now, long *sec, long *nsec) {
    if (now->sec < 2 || now->nsec < 0 || now->nsec >= 1000000000L) return -1;
    if (now->nsec == 0) {
        *sec = 1 - now->sec;
        *nsec = 0;
    } else {
        *sec = -now->sec;
        *nsec = 1000000000L - now->nsec;
    }
    return 0;
}

static int write_fresh_offsets(const struct timespec64 *monotonic, const struct timespec64 *boottime) {
    long mono_sec, mono_nsec, boot_sec, boot_nsec;
    char content[192];
    char *out = content;
    long fd;
    long written;
    if (offset_for_one_second(monotonic, &mono_sec, &mono_nsec) != 0) return -1;
    if (offset_for_one_second(boottime, &boot_sec, &boot_nsec) != 0) return -1;
    out = append_text(out, "monotonic ");
    out = append_long(out, mono_sec);
    *out++ = ' ';
    out = append_long(out, mono_nsec);
    *out++ = '\n';
    out = append_text(out, "boottime ");
    out = append_long(out, boot_sec);
    *out++ = ' ';
    out = append_long(out, boot_nsec);
    *out++ = '\n';
    fd = syscall4(sys_openat, at_fdcwd, (long)"/proc/self/timens_offsets", 1, 0);
    if (fd < 0) return -1;
    written = syscall3(sys_write, fd, (long)content, (long)(out - content));
    syscall1(sys_close, fd);
    return written == (long)(out - content) ? 0 : -1;
}

static int enter_children_time_namespace(void) {
    long fd = syscall4(sys_openat, at_fdcwd, (long)"/proc/self/ns/time_for_children", 0, 0);
    long result;
    if (fd < 0) return -1;
    result = syscall2(sys_setns, fd, 0);
    syscall1(sys_close, fd);
    return result < 0 ? -1 : 0;
}

static int clocks_are_fresh(void) {
    struct timespec64 monotonic;
    struct timespec64 boottime;
    if (clock_now(clock_monotonic, &monotonic) != 0) return 0;
    if (clock_now(clock_boottime, &boottime) != 0) return 0;
    return monotonic.sec >= 0 && monotonic.sec <= 5 && boottime.sec >= 0 && boottime.sec <= 5;
}

static int fail(const char *stage) {
    write_text(2, "myt time namespace shim failed: ");
    write_text(2, stage);
    write_text(2, "\n");
    return 111;
}

int shim_main(long *initial_stack) {
    long argc = initial_stack[0];
    char **argv = (char **)&initial_stack[1];
    char **envp = &argv[argc + 1];
    struct timespec64 monotonic;
    struct timespec64 boottime;
    if (clock_now(clock_monotonic, &monotonic) != 0) return fail("clock_monotonic");
    if (clock_now(clock_boottime, &boottime) != 0) return fail("clock_boottime");
    if (syscall1(sys_unshare, clone_newtime) < 0) return fail("unshare");
    if (write_fresh_offsets(&monotonic, &boottime) != 0) return fail("write_offsets");
    if (enter_children_time_namespace() != 0) return fail("setns");
    if (!clocks_are_fresh()) return fail("verify_clocks");
    write_text(2, "myt time namespace shim: fresh monotonic and boottime active\n");
    syscall3(sys_execve, (long)"/init.redroid", (long)argv, (long)envp);
    return fail("exec_init_redroid");
}

