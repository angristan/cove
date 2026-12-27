# Build and test Cove

Use a regular account on x86-64 Linux. The pinned Blood compiler requires
an x86-64-v3 CPU. Enable `nix-command` and `flakes` in Nix. The integration
suite also needs Python 3.11 or newer, a kernel with Landlock ABI 10 or later,
unprivileged user namespaces, OverlayFS and dummy network interfaces.

```sh
git clone https://github.com/angristan/cove.git
cd cove
nix flake check
nix build -L
./result/bin/cove --help
```

The [build](../default.nix) pins the Blood toolchain, generates the
[configuration](../src/config.blood) with store paths, runs the native Blood
tests, type checks and lints the package, then builds a release binary.
The compiler stays out of the sandbox. Nix supplies the C toolchain for
the Linux system calls and Python for the optional network proxy.

For a quick check without a project, run a command from a fresh directory:

```sh
cove="$PWD/result/bin/cove"
demo=$(mktemp -d)
(cd "$demo" && "$cove" -- bash -ec 'pwd; whoami')
rmdir "$demo"
```

## Integration tests

```sh
python3 -B network/test_egress.py
python3 -IB tests/smoke.py ./result/bin/cove
```

The first command checks the proxy policy with simulated routes. The second
starts real sandboxes with temporary workspaces and private state. It checks
package provisioning, cancellation, argument handling, exit status, file and
socket isolation, network groups and cache reuse across projects.

The workloads use local fixtures. Host Nix may download missing packages.
The optional suite also provisions Jekyll, Cargo, patchelf and Playwright
browsers, which can require large downloads:

```sh
python3 -IB tests/smoke.py ./result/bin/cove --toolchains
```

Run the integration suite on the host where you intend to use Cove. A
successful Nix build alone cannot establish that the host allows the
namespace and filesystem operations needed at runtime.
