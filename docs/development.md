# Build and test Dogrun

Use a regular account on Linux. The [pinned Blood compiler](https://github.com/anomalyco/blood/tree/v0.0.25#readme)
requires x86-64-v3 or an ARM64 CPU such as Graviton2 or the Raspberry Pi 5’s
Cortex-A76. ARM64 support is experimental.

Enable `nix-command` and `flakes` in Nix. The integration
suite also needs Bash, a kernel with Landlock ABI 10 or later, unprivileged
user namespaces and dummy network interfaces.

```sh
git clone https://github.com/angristan/dogrun.git
cd dogrun
nix flake check
nix build -L
./result/bin/dogrun --help
```

The [build](../default.nix) pins the Blood toolchain, generates the
[configuration](../src/config.blood) with store paths, runs the native Blood
tests, type checks and lints the package, then builds a release binary.
The Blood tests cover the [proxy policy](../src/egress.blood) with local
DNS and route fixtures. A [socket test](../src/dial_tests.blood) checks that Dogrun
never connects if interface binding fails. The launcher calls libc and the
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

```sh
nix run .#smoke -- ./result/bin/dogrun
```

Nix builds a separate [Blood test runner](../tests/main.blood). It copies
itself into temporary workspaces to check file and socket isolation from
inside Dogrun. On the host it checks provisioning, cancellation, argument
handling, exit status, network groups and cache reuse across projects.
It backdates manifests in temporary state to test GC, active tool locks
and reprovisioning. Cache cleanup tests use the same temporary state.
The runner uses [local registries](../tests/registry.blood) to test package
downloads and offline installs. Dogrun provisions Node.js and pnpm inside
the sandbox.

Host Nix may download missing packages. The optional suite also provisions
Go, Bun, uv, Jekyll, Cargo, Clang, patchelf and Playwright browsers, which
can require large downloads. It checks concurrent Bun installs, offline
reuse in a third workspace and Go compiler reuse across workspaces.
It also runs a temporary Playwright spec to check visible text and
`navigator.onLine` in Chromium:

```sh
nix run .#smoke -- ./result/bin/dogrun --toolchains
```

`nix flake check` builds the runner. Run the suite on the host where you
intend to use Dogrun to verify that it allows the namespace and filesystem
operations needed at runtime.
