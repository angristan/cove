# Recipes and troubleshooting

## First run

From a directory where you can create a test project, start a shell with Dogrun:

```sh
nix shell github:angristan/dogrun
```

Dogrun includes Bash and [common Unix tools](../nix/runtime.nix) in every
sandbox, so you can try it without requesting any packages. In that shell:

```sh
mkdir dogrun-demo && cd dogrun-demo

# Write one file in the project and one in the temporary home.
dogrun -- bash -c 'pwd > result.txt; touch "$HOME/marker"'

# Start a second sandbox in the same project.
dogrun -- bash -c 'cat result.txt; test ! -e "$HOME/marker" && echo "Fresh home"'
# /workspace
# Fresh home

# The project file is also on the host.
cat result.txt
# /workspace
```

If you see `/workspace` and `Fresh home`, both sandboxes saw the same
project but had separate home directories.

If the example fails, check the [requirements](../README.md#try-it) and
[troubleshooting table](#diagnose-a-failed-launch).

## Process a single file

Use `--scratch` to run a command without mounting the current directory
or the shared cache. You can run it from your home directory. Pass only
the data you want the command to read:

```sh
dogrun --scratch -- wc -l < notes.txt
```

For tools that need filenames, create files inside the sandbox. This
example converts a recording to mono at 16 kHz and writes the result to
standard output after FFmpeg finishes:

```sh
(
  set -C
  dogrun --scratch --packages ffmpeg -- bash -ec '
    cat > input.wav
    ffmpeg -loglevel error -i input.wav -ac 1 -ar 16000 output.wav
    cat output.wav
  ' < input.wav > output.wav
)
```

The host shell opens both files. `set -C` protects an existing regular
output file from being overwritten. A failed command can leave an empty
or partial output file on the host. Files created inside `/workspace` and
`/cache` disappear on exit, even on failure.

`--scratch` uses the [state directory](#choose-a-state-directory) for
both temporary directories. Choose a disk with enough free space. If the
state directory is on tmpfs, scratch files still consume memory. A crash
can [leave files behind](how-it-works.md#2-assemble-a-filesystem-for-one-command).

`--scratch` keeps the usual network policy, reuses Nix tools and conflicts
with `--cache-write`. For a command that needs your project files and a
fresh cache, use `--no-cache` alone.

## Pick tools for one command

The test commands assume you already have the project’s dependencies.
See [Downloads](#downloads) for a fresh checkout.

```sh
dogrun --packages nodejs,pnpm -- pnpm test
dogrun --packages go -- go test ./...
dogrun --packages llvmPackages.clang -- clang --version
dogrun --packages gcc -- bash -ec 'gcc -O2 hello.c -o /tmp/hello && /tmp/hello'
```

Repeat `--packages` on each invocation. Use a nixpkgs attribute name or
a dotted path such as `llvmPackages.clang`.
The [resolver](../nix/package.nix) also maps `pnpm`, `git` and
`playwright-browsers` to specific outputs. It accepts neither Nix expressions
nor arbitrary flake URLs.

`--packages` adds executables to `PATH`. For a Python script that uses
only the standard library, run `dogrun --packages python3 -- python3 script.py`.
To import third-party modules, request `python3` and the corresponding
`python3Packages.<name>` attributes together:

```sh
dogrun --scratch --packages python3,python3Packages.pillow,python3Packages.jinja2 -- \
  python3 -c 'from PIL import Image; from jinja2 import Template'
```

Dogrun uses Nix’s `python3.withPackages` to include the modules and their
Python dependencies. Package order doesn’t affect imports. Without an explicit
`python3`, you still get the requested packages’ commands on `PATH`.

Save results in `/workspace` if you want to keep them. The compiler example
leaves the executable in `/tmp`, so it disappears on exit.

### Run a pipeline

In `dogrun --packages go -- go test ./... | tee test.log`, `go test` runs
inside Dogrun and `tee` runs on the host. By default, the shell reports
the exit status of `tee` even if the tests fail. Run the whole pipeline
inside Dogrun with Bash:

```sh
dogrun --packages go -- bash -eo pipefail -c 'go test ./... | tee test.log'
```

The single quotes keep the host shell from interpreting `|` or redirects
like `>`. With `pipefail`, the pipeline fails if any stage fails. `-e`
stops Bash on that failure. You keep `test.log` in the project either way.

### Allow more time to provision tools

If a tool needs a long local build, set `DOGRUN_PROVISION_TIMEOUT` **on the
host** to a positive whole number of seconds. The default is `1800` (30 minutes).

```sh
DOGRUN_PROVISION_TIMEOUT=3600 dogrun --packages llvmPackages.clang -- clang --version
```

Each package that needs provisioning gets its own deadline. Waiting in the
queue, running `nix build` and querying the package’s dependencies all count
toward that limit. Cached tools skip the queue. The timeout doesn’t apply
to cache hits or to the command inside the sandbox.

If provisioning times out, Dogrun exits with status `125` before starting
your command. Check for other launches using the same state directory and
read any preceding Nix errors. A build in the Nix daemon can continue
after Dogrun stops the Nix client.

## Downloads

`--packages nodejs,pnpm` supplies Node.js and pnpm. Run `pnpm install` to
populate `node_modules` in the project. For a reviewed project with a
lockfile, split installation from testing:

```sh
dogrun --network --packages nodejs,pnpm -- \
  pnpm install --frozen-lockfile --ignore-scripts --ignore-pnpmfile
dogrun --packages nodejs,pnpm -- pnpm test
```

`--network` enables the proxy for the install. pnpm saves downloaded packages
in `/cache/pnpm` for future installs. `node_modules` stays in the project.

**Check the whole worktree and cache before enabling the proxy.** The tunnel
allows uploads to public IPv4 destinations on port 443. Clients must honor
`HTTPS_PROXY` and use CONNECT. The proxy does not inspect tunnel traffic or
enforce TLS. The workload cannot make direct DNS or outbound connections.

Linux chooses the interface for each destination. You can have several
default routes, for example when both Wi-Fi and Ethernet are connected.
The selected interface and gateway must appear together in
`ip -4 route show default`. Dogrun also checks that binding to the interface
keeps the same route.

A `403` **in response to CONNECT** means Dogrun couldn’t open the tunnel.
Check the destination and port, then DNS on the host. Dogrun rejects the
whole answer if any IPv4 address is non-public. A failed DNS lookup, a
route without a gateway, a VPN that changes the route or a failed TCP
connection can all produce the same `403`. If CONNECT succeeded and the
site returned `403` over HTTPS, check your access to the site.

These checks apply to `--network`. Nix uses the host’s network to provision
tools before the sandbox starts, even for an offline command.

## Reuse a cache

By default, Dogrun mounts `cache/` from the host state directory at `/cache`.
Every command using that state can read and change the entire cache,
including logs, even across projects and with `--network`. Tools must coordinate
their own concurrent writes. Use separate state directories for projects
you trust differently.

Everything under `/cache` persists regardless of `--packages`. Dogrun sets
these paths so tools can reuse downloads and builds:

| Setting | What uses it | Path inside Dogrun |
| --- | --- | --- |
| `XDG_CACHE_HOME` | Tools that follow the XDG cache convention | `/cache/xdg` |
| `GOMODCACHE` | Go modules | `/cache/go` |
| `npm_config_cache` | npm downloads and logs | `/cache/npm` |
| `PNPM_CONFIG_STORE_DIR` | pnpm store | `/cache/pnpm` |
| `UV_CACHE_DIR` | uv | `/cache/uv` |

Go caches builds in `/cache/xdg/go-build` and Bun caches packages in
`/cache/xdg/.bun/install/cache`. Tools that cache files in the temporary
home may need an explicit path under `/cache`.

With `--packages cargo`, Dogrun also shares the registry at
`/cache/cargo-registry` and [Cargo’s lock files](how-it-works.md#how-concurrent-writes-work).
`target/` stays in the project.

Use `--cache-write` for [maintenance](#clear-a-shared-cache) or tools that
need exclusive access. If the cache stays busy, Dogrun reports `sandbox cache
busy`. `--no-cache` gives one command an empty, temporary `/cache` even
while another has exclusive access.

With a `bun.lock` in your project, you can populate Bun’s cache once and
install the same dependencies in another checkout offline:

```sh
dogrun --network --packages bun -- bun install --frozen-lockfile --ignore-scripts
# In the other checkout:
dogrun --packages bun -- bun install --offline --frozen-lockfile --ignore-scripts
```

With a populated, private pnpm cache on the same filesystem as the project,
you can request reflinks on filesystems such as Btrfs:

```sh
dogrun --packages nodejs,pnpm -- \
  pnpm install --offline --frozen-lockfile --ignore-scripts \
  --ignore-pnpmfile --package-import-method=clone
```

### Choose a state directory

For a separate cache, set `SANDBOX_STATE` **on the host** to an absolute
path outside the project. Use a private directory on a local filesystem.
Set it consistently across terminals that need to share a network group.

```sh
export SANDBOX_STATE="$HOME/.local/state/dogrun-project-a"
```

Without `SANDBOX_STATE`, Dogrun uses `$XDG_STATE_HOME/dogrun` if `XDG_STATE_HOME`
is an absolute path. Otherwise it uses `~/.local/state/dogrun`. Changing the
state directory leaves existing caches and roots in their original location.

**Older cache layouts:** Stop older commands using this state directory first.
The first cached run takes an exclusive lock and renames tool directories
from `shared/` back into `cache/` without copying them. It also recovers
directories left in `shared.tmp/` by an interrupted migration. Use a separate
state directory if you still need to run an older version.

If a destination already contains files, Dogrun stops and reports both paths.
Move the destination aside and retry. Keep the copy until you’ve checked
the restored cache.

Run a cached command such as `dogrun -- true` to finish migration before
using `cache info` or `cache clean`. Both refuse an incomplete layout.

### Release unused Nix tools

Preview the candidates first:

```sh
dogrun gc --dry-run
dogrun gc --older-than 7d --dry-run
```

The preview defaults to 30 days. It shows each eligible toolchain’s path
and last recorded request in UTC. For an interrupted build with no manifest,
it shows the root link’s modification time instead. The preview leaves roots
and timestamps intact. A later collection checks eligibility again, so a tool
you’ve started using in the meantime stays available.

To release tools, specify the age explicitly:

```sh
dogrun gc --older-than 30d
```

Choose a positive whole number of days. This example releases tools whose
last recorded request was more than 30 days ago. It checks all nixpkgs
revisions in the selected state directory, including old pins. It skips
tools in use or waiting for provisioning, even with `--no-cache`.

Dogrun records a request by updating the modification time of the tool’s
`paths` manifest at most once every 24 hours. The recorded time can lag
the latest request by up to a day. A long-running server keeps its tools
until it exits. Stop jobs launched by older versions before the first GC:
they don’t hold these locks, and their timestamps reflect provisioning.

GC removes the selected manifests and Nix root links. It leaves `/cache`
alone. Nix can reclaim store paths once nothing else references them.
The next request provisions the tool again, which may require a download.
Dogrun runs no background collection. To automate this, schedule the command
as the same user with the same state directory before your usual Nix GC.

### Clear a shared cache

```sh
dogrun cache info
```

Check the reported path before cleaning. The size is disk usage (`du -shx`).
Concurrent writes can change it, and shared files or snapshots can reduce
the space you get back.

```sh
dogrun cache clean
```

This deletes **everything under `/cache`** for every project sharing this
state directory, including logs and offline downloads. Workspaces and Nix
tools stay intact. Stop cached commands first, including servers. If another
command holds the cache lock, cleanup fails with `sandbox cache busy`.
Commands running with `--no-cache` can keep going.

For selective cleanup, use a tool’s own command with exclusive access:

```sh
dogrun --cache-write --packages go -- go clean -modcache
dogrun --cache-write --packages nodejs -- npm cache clean --force
```

For a single cold build, use `--no-cache` to leave saved data intact.

## Run a CUDA program

Use `--gpu nvidia` on a Linux host with one NVIDIA GPU. To check the
driver without installing a machine learning framework, run this from
a dedicated working directory:

```sh
dogrun --gpu nvidia --packages python3 -- python3 -I -c '
import ctypes as c
cuda = c.CDLL("libcuda.so.1")
count = c.c_int()
for rc in [cuda.cuInit(0), cuda.cuDeviceGetCount(c.byref(count))]:
    if rc:
        raise SystemExit(f"CUDA driver error: {rc}")
print("CUDA devices:", count.value)
'
```

Expect `CUDA devices: 1`. Your account needs read and write access to
`/dev/nvidia0`, `/dev/nvidiactl` and `/dev/nvidia-uvm`. Dogrun mounts those
three nodes and allows device ioctls on them. Only use this option with
code you trust: it gives the workload direct access to the host GPU driver.
Other jobs can compete for memory and compute time.

Dogrun reads `/sys/module/nvidia/version` and looks for `libcuda`,
`libnvidia-ptxjitcompiler` and `libnvidia-gpucomp` with that exact version
in one directory. It checks `/run/opengl-driver/lib`, the architecture’s
multiarch directory under `/usr/lib`, `/usr/lib64` and `/usr/lib`. It mounts
the files read-only at `/run/nvidia` and sets `LD_LIBRARY_PATH` to that
directory. A missing driver, library or device stops the launch.

Supply any CUDA runtime libraries and framework packages your program needs.
The flag leaves the network and cache settings unchanged. It does not expose
the host CUDA toolkit, `nvidia-smi` or display devices.

## Test a local server

If the test suite starts its own server, use the default network. The
server and client can use `localhost` for the lifetime of the command.
Concurrent runs can bind the same port.

```sh
dogrun --packages bun -- bun test
```

To check that a suite works with TCP and UDP blocked, add `--no-loopback`.
Choose at most one of `--no-loopback`, `--group`, `--browser-group` and
`--network`. The proxy mode reserves TCP connections for the HTTPS relay.

## Share a local server

Use `--group demo` to give two commands a private `localhost`. Open two
terminals in the same project directory. If you used the
[first run example](#first-run), enter `nix shell github:angristan/dogrun`
in the second terminal too.

```sh
# Terminal 1: serve the current directory until you press Ctrl+C
dogrun --group demo --packages busybox -- busybox httpd -f -p 127.0.0.1:8000

# Terminal 2: read the file created in the first run example
dogrun --group demo --packages curl -- curl -fsS http://127.0.0.1:8000/result.txt
# /workspace
```

The host’s `localhost:8000` stays separate. The private network disappears
when the last member exits.

## Run browser tests without internet

Chromium can treat a loopback-only machine as offline. `--browser-group`
adds a disconnected dummy interface so applications that check
`navigator.onLine` can exercise their online UI. The kernel must support
dummy network interfaces.

```sh
# Terminal 1
dogrun --browser-group ui --packages nodejs,pnpm -- pnpm dev

# Terminal 2, same project directory
dogrun --browser-group ui --packages nodejs,pnpm,playwright-browsers -- \
  pnpm exec playwright test
```

The project’s Playwright client must match the browser revision in the
pinned nixpkgs. Dogrun sets the browser path and font configuration. For
offline UI tests, use `--group ui` on both commands. The two modes have
independent networks, even with the same name.

## Diagnose a failed launch

| Symptom | Check |
| --- | --- |
| `Landlock ABI 10 or later is required` | The running kernel must provide that ABI and enable Landlock. Dogrun won’t silently reduce isolation. |
| Bubblewrap reports `Operation not permitted` | Check whether the host permits unprivileged user namespaces. Run as a regular user. |
| `No space left on device` | Run `df -h /workspace /cache /tmp /home /dev/shm` inside the same sandbox. Check the [tmpfs limits](how-it-works.md#where-the-boundary-ends) and free space on the host. |
| `sandbox cache busy` | Migration, `cache clean` or `--cache-write` needs exclusive access. Stop other cached commands, retry later or use `--no-cache` for a temporary cache. |
| `command not found` | Request the package with `--packages` and check its executable name. A host `nix shell` does not pass its `PATH` through. |
| Nix failed to provision a package | Read the preceding Nix error. Check the package name, host Nix access and whether local builds are allowed. |
| Invalid `DOGRUN_PROVISION_TIMEOUT` | Set a positive whole number of seconds on the host, without a suffix, or unset the variable to restore the default. |
| Provisioning timed out | Check for a busy queue or a slow Nix build. [Adjust the timeout](#allow-more-time-to-provision-tools) on the host if needed. |
| `403` during CONNECT | Check the [proxy requirements](#downloads), including DNS, the host route and connectivity to port 443. |
| A client cannot reach a server | For one invocation, omit `--no-loopback` and `--network`. For separate invocations, match the directory, state, group flag and name. The host browser cannot reach a private group directly. |
