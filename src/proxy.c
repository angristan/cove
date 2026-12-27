#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <poll.h>
#include <signal.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

// One control pipe, one listener and at most 32 concurrent tunnels. Re-exec
// the worker so no runtime or resolver state is shared across connections.
enum { LIMIT = 32 };

static void reap(int fd, pid_t pid) {
    close(fd);
    while (waitpid(pid, NULL, 0) < 0 && errno == EINTR) {}
}

int cove_serve(int listener) {
    // Keep an exited worker's PID reserved until waitpid, even if the
    // caller inherited SIG_IGN for SIGCHLD.
    if (signal(SIGCHLD, SIG_DFL) == SIG_ERR) return -1;
    struct pollfd fds[2 + LIMIT] = {{0, POLLIN, 0}, {listener, POLLIN, 0}};
    pid_t pids[2 + LIMIT];
    int n = 2, result = -1;
    pid_t parent = getpid();
    for (;;) {
        if (poll(fds, n, -1) < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (fds[0].revents) { result = 0; break; }
        for (int i = n - 1; i >= 2; --i) {
            if (!fds[i].revents) continue;
            reap(fds[i].fd, pids[i]);
            fds[i] = fds[--n];
            pids[i] = pids[n];
        }
        if (!fds[1].revents) continue;
        int client = accept4(listener, NULL, NULL, SOCK_CLOEXEC);
        if (client < 0) {
            if (errno == EINTR || errno == ECONNABORTED || errno == EAGAIN) continue;
            break;
        }
        if (n == 2 + LIMIT) { close(client); continue; }
        pid_t pid = fork();
        if (pid == 0) {
            if (prctl(PR_SET_PDEATHSIG, SIGKILL) < 0 || getppid() != parent ||
                dup2(client, 0) < 0) _exit(125);
            execl("/proc/self/exe", "cove", "__connect", (char *)NULL);
            _exit(125);
        }
        close(client);
        if (pid < 0) continue;
        int fd = syscall(SYS_pidfd_open, pid, 0);
        if (fd < 0) {
            kill(pid, SIGKILL);
            while (waitpid(pid, NULL, 0) < 0 && errno == EINTR) {}
            continue;
        }
        fds[n] = (struct pollfd){.fd = fd, .events = POLLIN};
        pids[n++] = pid;
    }
    for (int i = 2; i < n; ++i) {
        kill(pids[i], SIGKILL);
        reap(fds[i].fd, pids[i]);
    }
    return result;
}

static int64_t millis(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

// Bound the entire header, including the time spent waiting for fragments.
// Return just the request line. Clients must wait for 200 before sending data.
int64_t cove_request(char *buf, size_t size) {
    int64_t deadline = millis() + 8000;
    struct pollfd client = {.fd = 0, .events = POLLIN};
    size_t used = 0;
    while (used < size) {
        int64_t left = deadline - millis();
        if (left <= 0 || poll(&client, 1, left) <= 0) break;
        ssize_t got = recv(0, buf + used, size - used, 0);
        if (got <= 0) break;
        size_t start = used > 3 ? used - 3 : 0;
        used += got;
        char *end = memmem(buf + start, used - start, "\r\n\r\n", 4);
        if (!end) continue;
        if (end + 4 != buf + used) break;
        return (char *)memmem(buf, used, "\r\n", 2) - buf;
    }
    return -1;
}

void cove_reject(void) {
    static const char denied[] = "HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n";
    send(0, denied, sizeof(denied) - 1, MSG_NOSIGNAL | MSG_DONTWAIT);
}

// Blood 0.0.23 limits DNS input to 253 bytes including the final dot.
// Ask libc for IPv4 only and keep the absolute name even at maximum length.
int64_t cove_resolve(const char *host, uint32_t *addresses, size_t capacity) {
    char name[255];
    size_t len = strlen(host);
    if (!len || len > 253) return -1;
    memcpy(name, host, len);
    name[len] = '.';
    name[len + 1] = '\0';
    struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_STREAM};
    struct addrinfo *answers;
    if (getaddrinfo(name, "443", &hints, &answers)) return -1;
    size_t n = 0;
    for (struct addrinfo *a = answers; a; a = a->ai_next) {
        if (n == capacity || a->ai_family != AF_INET || a->ai_addrlen < sizeof(struct sockaddr_in)) {
            freeaddrinfo(answers);
            return -1;
        }
        addresses[n++] = ntohl(((struct sockaddr_in *)a->ai_addr)->sin_addr.s_addr);
    }
    freeaddrinfo(answers);
    return n;
}

static int write_timeout(int fd, int seconds) {
    struct timeval limit = {.tv_sec = seconds};
    return setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &limit, sizeof(limit));
}

// Connect to exactly the address and device selected by the policy. There
// is no fallback to an unbound socket, even when binding is unsupported.
int cove_dial(uint32_t address, const char *dev) {
    int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    struct sockaddr_in dst = {
        .sin_family = AF_INET, .sin_port = htons(443), .sin_addr.s_addr = htonl(address)
    };
    if (setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, dev, strlen(dev) + 1) ||
        write_timeout(fd, 10) || connect(fd, (struct sockaddr *)&dst, sizeof(dst))) {
        close(fd);
        return -1;
    }
    return fd;
}

static int send_all(int fd, const char *data, size_t len) {
    int64_t deadline = millis() + 30000;
    struct pollfd out = {.fd = fd, .events = POLLOUT};
    while (len) {
        ssize_t n = send(fd, data, len, MSG_NOSIGNAL | MSG_DONTWAIT);
        if (n < 0 && errno == EAGAIN) {
            int64_t left = deadline - millis();
            if (left <= 0 || poll(&out, 1, left) <= 0) return -1;
            continue;
        }
        if (n <= 0) return -1;
        data += n;
        len -= n;
    }
    return 0;
}

void cove_tunnel(int upstream) {
    static const char ready[] = "HTTP/1.1 200 Connection Established\r\n\r\n";
    struct pollfd pair[] = {{0, POLLIN, 0}, {upstream, POLLIN, 0}};
    char data[65536];
    if (send_all(0, ready, sizeof(ready) - 1)) return;
    while (poll(pair, 2, 90000) > 0) {
        for (int i = 0; i < 2; ++i) {
            if (!pair[i].revents) continue;
            ssize_t n = recv(pair[i].fd, data, sizeof(data), 0);
            if (n <= 0 || send_all(pair[1 - i].fd, data, n)) return;
        }
    }
}
