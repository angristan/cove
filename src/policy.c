#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/capability.h>
#include <linux/landlock.h>
#include <net/if.h>
#include <stdint.h>
#include <sys/ioctl.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <unistd.h>

// POSIX record locks cover the entire file and are independent of flock.
int policy_member(int fd) {
    struct flock lock = {.l_type = F_WRLCK, .l_whence = SEEK_SET};
    if (fcntl(fd, F_GETLK, &lock) < 0)
        return -1;
    if (lock.l_type == F_UNLCK)
        return 0;
    if (lock.l_pid <= 0) {
        errno = EINVAL;
        return -1;
    }
    return lock.l_pid;
}

int policy_register(int fd) {
    struct flock lock = {.l_type = F_RDLCK, .l_whence = SEEK_SET};
    return fcntl(fd, F_SETLK, &lock);
}

static int close_after(int fd, int result) {
    int saved = errno;
    close(fd);
    errno = saved;
    return result;
}

int policy_loopback(void) {
    int fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return -1;
    struct ifreq iface = {.ifr_name = "lo"};
    if (ioctl(fd, SIOCGIFFLAGS, &iface) < 0)
        return close_after(fd, -1);
    iface.ifr_flags |= IFF_UP;
    return close_after(fd, ioctl(fd, SIOCSIFFLAGS, &iface));
}

int policy_net_admin(void) {
    struct __user_cap_header_struct header = {.version = _LINUX_CAPABILITY_VERSION_3};
    unsigned mask = 1U << CAP_NET_ADMIN;
    struct __user_cap_data_struct data[_LINUX_CAPABILITY_U32S_3] = {
        {.effective = mask, .permitted = mask, .inheritable = mask}
    };
    if (syscall(SYS_capset, &header, data) < 0)
        return -1;
    return prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_RAISE, CAP_NET_ADMIN, 0L, 0L);
}

int policy_drop_caps(void) {
    struct __user_cap_header_struct header = {.version = _LINUX_CAPABILITY_VERSION_3};
    struct __user_cap_data_struct data[_LINUX_CAPABILITY_U32S_3] = {0};
    return syscall(SYS_capset, &header, data);
}

int policy_abi(void) {
    return syscall(SYS_landlock_create_ruleset, NULL, 0, LANDLOCK_CREATE_RULESET_VERSION);
}

int policy_ruleset(uint64_t fs, uint64_t net, uint64_t scope) {
    // Use only the ABI prefix through scoped, regardless of newer headers.
    uint64_t attr[] = {fs, net, scope};
    return syscall(SYS_landlock_create_ruleset, attr, sizeof(attr), 0);
}

int policy_path(int fd, const char *path, uint64_t access) {
    int parent = open(path, O_PATH | O_CLOEXEC);
    if (parent < 0)
        return -1;
    struct landlock_path_beneath_attr rule = {.allowed_access = access, .parent_fd = parent};
    return close_after(parent, syscall(SYS_landlock_add_rule, fd, LANDLOCK_RULE_PATH_BENEATH, &rule, 0));
}

int policy_port(int fd, uint64_t port, uint64_t access) {
    struct landlock_net_port_attr rule = {.allowed_access = access, .port = port};
    return syscall(SYS_landlock_add_rule, fd, LANDLOCK_RULE_NET_PORT, &rule, 0);
}

int policy_no_new_privs(void) {
    return prctl(PR_SET_NO_NEW_PRIVS, 1UL, 0UL, 0UL, 0UL);
}

int policy_restrict_self(int fd) {
    return syscall(SYS_landlock_restrict_self, fd, 0);
}
