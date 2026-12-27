#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <sys/file.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <unistd.h>

// Keep private descriptors above stdio even when a caller closed a stream.
int cove_stdio(void) {
    for (int i = 0; i < 3; i++) {
        if (fcntl(i, F_GETFD) < 0 && (errno != EBADF || open("/dev/null", O_RDWR) != i))
            return -1;
    }
    return close_range(3, ~0U, CLOSE_RANGE_CLOEXEC);
}

int cove_pdeathsig(void) {
    return prctl(PR_SET_PDEATHSIG, SIGKILL, 0L, 0L, 0L);
}

int cove_private(const char *path) {
    struct stat st;
    return lstat(path, &st) == 0 && S_ISDIR(st.st_mode)
        && st.st_uid == getuid() && !(st.st_mode & 077);
}

int cove_lock(const char *path, int op) {
    int fd = open(path, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) return -1;
    // Bubblewrap may report exit just before PID 1 closes --sync-fd.
    for (int retries = 0;;) {
        if (flock(fd, op) == 0) return fd;
        if (errno == EINTR) continue;
        if (errno == EWOULDBLOCK && retries++ < 10) {
            usleep(1000);
            continue;
        }
        int saved = errno;
        close(fd);
        errno = saved;
        return -1;
    }
}
