# Build and test Dogrun

Use a regular account on Linux. On x86-64, [Blood 0.0.30](https://github.com/anomalyco/blood/tree/v0.0.30#readme)
requires an x86-64-v3 CPU. On ARM64, the compiler runs on any 64-bit Arm CPU,
but [the programs it builds](https://github.com/grisetio/blood-nix/tree/82264fca885bc695f2dcfacbdfcfebef2db07d31#platforms)
require Armv8.2 with dot product. ARM64 support is experimental.

Enable `nix-command` and `flakes` in Nix. To run the integration suite,
you’ll also need Bash and coreutils on the host, a kernel with Landlock
ABI 10 or later, unprivileged user namespaces and dummy network interfaces.
The runner executes files in temporary workspaces. If `/tmp` is mounted
`noexec`, set `TMPDIR` to a writable directory on a filesystem that allows
execution.

```sh
git clone https://github.com/angristan/dogrun.git
cd dogrun
nix flake check
nix build -L
./result/bin/dogrun --help
```

`nix flake check` builds both the CLI and the integration test runner.
On x86-64 it also checks the workflow and local documentation links.
`nix build -L` gives you the CLI at `./result/bin/dogrun`.

The [CLI build](../default.nix) pins the Blood toolchain, generates the
[configuration](../src/config.blood) with store paths, runs the native Blood
tests, type checks and lints the package, then builds a release binary.
The Blood tests cover the [proxy policy](../src/egress.blood) with local
DNS and route fixtures. A [socket test](../src/dial_tests.blood) checks that Dogrun
never connects if interface binding fails. Another [test](../src/tunnel_tests.blood)
uses local sockets to check that a successful CONNECT tunnel relays data in
both directions without internet access. The launcher calls libc and the
Linux kernel through Blood’s foreign function interface. The compiler stays
out of the sandbox.

For a quick check without a project, run a command from a fresh directory:

```sh
dogrun="$PWD/result/bin/dogrun"
demo=$(mktemp -d)
(cd "$demo" && "$dogrun" -- bash -ec 'pwd; whoami')
rmdir "$demo"
```

## Integration tests

`nix flake check` doesn’t run the integration suite. Run it explicitly on
the host where you intend to use Dogrun to verify that it allows the
namespace and filesystem operations needed at runtime:

```sh
nix run .#smoke -- ./result/bin/dogrun
```

The [Blood test runner](../tests/main.blood) copies itself into temporary
workspaces to check file and socket isolation from inside Dogrun. On the
host it checks provisioning, cancellation, argument handling, exit status,
private loopback, `--no-loopback`, network groups and cache reuse across projects.
It backdates manifests in temporary state to test GC, active tool locks
and reprovisioning. Cache cleanup tests use the same temporary state.

Nix provisions Node.js and pnpm on the host before Dogrun starts the
sandbox. Nix may download missing tools. Inside the sandbox, the runner
uses [local registries](../tests/registry.blood) to test package downloads
and offline installs.

The optional suite also provisions
Go, Bun, uv, Python with Jinja, Pillow and Pygments, Jekyll, Cargo, Clang,
patchelf and Playwright browsers, which can require large downloads.
It checks concurrent Bun installs, offline
reuse in a third workspace and Go compiler reuse across workspaces.
It also runs a temporary Playwright spec to check visible text and
`navigator.onLine` in Chromium:

```sh
nix run .#smoke -- ./result/bin/dogrun --toolchains
```

### Optional NVIDIA check

On a host with [one NVIDIA GPU](recipes.md#run-a-cuda-program), run the
[hardware test](../tests/nvidia.py) from a clean checkout after `nix build`:

```sh
./result/bin/dogrun --gpu nvidia --no-loopback --no-cache --packages python3 -- python3 -I tests/nvidia.py
```

This initializes the CUDA driver, counts devices and checks that Landlock
still blocks TCP connections. The regular suite needs no GPU.

## Continuous integration

[GitHub Actions](../.github/workflows/ci.yml) evaluates both architectures
and runs the build and unit tests on native x86-64 and ARM64 runners.
The full integration suite runs on x86-64 in a [NixOS VM](../nix/integration.nix)
with a recent kernel and no network adapter. Its Nix store includes the
test dependencies so Dogrun can provision them offline.

On x86-64 Linux with KVM available to the Nix builder, run all native checks
and the integration suite together. Nix can prepare the VM while it builds
Dogrun:

```sh
nix build -L --no-link .#ci
```

To rerun just the integration suite when Nix has cached the result, use
`nix build -L --no-link --rebuild .#integration`.

With the pinned Nixpkgs on ARM64 Linux, Nix checks the patched compiler
before rebuilding the standard library. CI checks the installed binaries
again, including cache hits. When updating Blood or Nixpkgs, review the
patched binaries and refresh [both hashes](../nix/blood-arm64.sha256).
The loader path is part of each binary.

GitHub Actions caches the patched Blood compiler and its standard library
separately for each architecture. Every job checks the archive’s SHA-256
before importing it. A missing or mismatched archive triggers a normal build.

When a toolchain or Nixpkgs update changes the compiler’s store path, the
first successful push to `main` exports fresh archives. Copy each runner’s
`blood.nar` checksum from the export step into its `blood-sha256` entry in
the workflow. Only use checksums from a trusted `main` build. To replace a
corrupt cache entry, bump the `blood-v1` prefix in the cache key.
