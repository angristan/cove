// Exercise the actual dial path without sending any traffic, even on failure.
#include <arpa/inet.h>
#include <assert.h>
#include <errno.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

int cove_dial(uint32_t address, const char *dev);
static int deny_bind, binds, connects;

int __wrap_setsockopt(int fd, int level, int opt, const void *value, socklen_t len) {
    assert(fd >= 0 && level == SOL_SOCKET);
    if (opt == SO_SNDTIMEO) return 0;
    assert(opt == SO_BINDTODEVICE && len == sizeof("en0") && !strcmp(value, "en0"));
    binds++;
    if (!deny_bind) return 0;
    errno = EPERM;
    return -1;
}

int __wrap_connect(int fd, const struct sockaddr *addr, socklen_t len) {
    const struct sockaddr_in *dst = (const struct sockaddr_in *)addr;
    assert(fd >= 0 && len == sizeof(*dst) && dst->sin_family == AF_INET);
    assert(ntohs(dst->sin_port) == 443 && ntohl(dst->sin_addr.s_addr) == 0x01020304);
    assert(!deny_bind && binds == 2);
    connects++;
    return 0;
}

int main(void) {
    deny_bind = 1;
    assert(cove_dial(0x01020304, "en0") == -1);
    assert(binds == 1 && connects == 0);

    deny_bind = 0;
    int fd = cove_dial(0x01020304, "en0");
    assert(fd >= 0 && connects == 1);
    close(fd);
}
