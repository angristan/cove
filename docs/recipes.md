# Recipes and troubleshooting

## First run

From a directory where you can create a test project, start a shell with Cove:

```sh
nix shell github:angristan/cove
```

Cove includes Bash and [common Unix tools](../nix/runtime.nix) in every
sandbox, so you can try it without requesting any packages. In that shell:

```sh
mkdir cove-demo && cd cove-demo

# Write one file in the project and one in the temporary home.
cove -- bash -c 'pwd > result.txt; touch "$HOME/marker"'

# Start a second sandbox in the same project.
cove -- bash -c 'cat result.txt; test ! -e "$HOME/marker" && echo "Fresh home"'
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

## Pick tools for one command

```sh
cove --packages nodejs,pnpm -- pnpm test
cove --packages go -- go test ./...
cove --packages llvmPackages.clang -- clang --version
cove --packages gcc -- bash -ec 'gcc -O2 hello.c -o /tmp/hello && /tmp/hello'
```

Repeat `--packages` on each invocation. Use a nixpkgs attribute name or
a dotted path such as `llvmPackages.clang`.
The [resolver](../nix/package.nix) also maps `pnpm`, `git` and
`playwright-browsers` to specific outputs. It accepts neither Nix expressions
nor arbitrary flake URLs.

Use `-- bash -ec '…'` for pipelines, redirects and multiple commands. Save
results in `/workspace` if you want to keep them. The compiler example leaves
the executable in `/tmp`, so it disappears on exit.

## Downloads

`--packages nodejs,pnpm` supplies Node.js and pnpm. Run `pnpm install` to
populate `node_modules` in the project. For a reviewed project with a
lockfile, split installation from testing:

```sh
cove --network --cache-write --packages nodejs,pnpm -- \
  pnpm install --frozen-lockfile --ignore-scripts --ignore-pnpmfile
cove --packages nodejs,pnpm -- pnpm test
```

`--network` enables the proxy. `--cache-write` saves downloaded packages
for future installs. Omit `--cache-write` if a development server is running
with the same state directory. The installed `node_modules` stays in the project
either way.

**Check the whole worktree and cache before enabling the proxy.** The tunnel
allows uploads to public IPv4 destinations on port 443. Clients must honor
`HTTPS_PROXY` and use CONNECT. The proxy does not inspect tunnel traffic or
enforce TLS. The workload cannot make direct DNS or outbound connections.

Linux chooses the interface for each destination. You can have several
default routes, for example when both Wi-Fi and Ethernet are connected.
The selected interface and gateway must appear together in
`ip -4 route show default`. Cove also checks that binding to the interface
keeps the same route.

If you get a `403`, check for a route without a gateway or a VPN that
routes the destination through a different interface or gateway. Cove
rejects the request instead of trying another interface. These checks
apply to `--network`. Nix uses the host’s network to provision tools.

## Reuse a cache

By default, each command gets a disposable writable layer over the shared
cache. This also applies to `--network`, so downloads can run alongside
tests and servers. Use `--cache-write` to update the shared cache online or
offline. The writer needs exclusive access until it exits.

This example demonstrates the difference without downloading anything:

```sh
cove --cache-write -- bash -ec 'echo saved > /cache/example'
cove -- bash -ec 'echo temporary > /cache/example; cat /cache/example'
# temporary
cove -- cat /cache/example
# saved
```

Cove points npm, pnpm, uv, Go modules and the XDG cache at `/cache`.
Requesting `cargo` also maps Cargo’s registry there. Its configuration,
credentials and Git checkouts stay in the disposable home. Other tools may
need an explicit cache directory.

With a populated, private pnpm cache on the same filesystem as the project,
you can request reflinks on filesystems such as Btrfs:

```sh
cove --cache-write --packages nodejs,pnpm -- \
  pnpm install --offline --frozen-lockfile --ignore-scripts \
  --ignore-pnpmfile --package-import-method=clone
```

For a separate cache, set `SANDBOX_STATE` **on the host** to an absolute,
private directory outside the project. Set it consistently across terminals
that need to share a network group.

```sh
export SANDBOX_STATE="$HOME/.local/state/cove-project-a"
```

Without `SANDBOX_STATE`, Cove uses `$XDG_STATE_HOME/cove` if `XDG_STATE_HOME`
is an absolute path. Otherwise it uses `~/.local/state/cove`. Changing the
state directory leaves existing caches and roots in their original location.

`cache/` holds package-manager data.
`tools/` holds manifests and Nix garbage collection roots. When no launchers
use the state directory, you can remove obsolete pin directories under
`tools/` to release their roots. Nix can then collect unused store paths.

## Share a local server

Use `--group demo` to give two commands a private `localhost`. Open two
terminals in the same project directory. If you used the
[first run example](#first-run), enter `nix shell github:angristan/cove`
in the second terminal too.

```sh
# Terminal 1: serve the current directory until you press Ctrl+C
cove --group demo --packages busybox -- busybox httpd -f -p 127.0.0.1:8000

# Terminal 2: read the file created in the first run example
cove --group demo --packages curl -- curl -fsS http://127.0.0.1:8000/result.txt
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
cove --browser-group ui --packages nodejs,pnpm -- pnpm dev

# Terminal 2, same project directory
cove --browser-group ui --packages nodejs,pnpm,playwright-browsers -- \
  pnpm exec playwright test
```

The project’s Playwright client must match the browser revision in the
pinned nixpkgs. Cove sets the browser path and font configuration. For
offline UI tests, use `--group ui` on both commands. The two modes have
independent networks, even with the same name.

## Diagnose a failed launch

| Symptom | Check |
| --- | --- |
| `Landlock ABI 10 or later is required` | The running kernel must provide that ABI and enable Landlock. Cove won’t silently reduce isolation. |
| Bubblewrap reports `Operation not permitted` | Check whether the host permits unprivileged user namespaces and OverlayFS mounts. Run as a regular user. |
| `sandbox cache busy` | A writer needs the cache to itself. Stop other commands using that state, including servers, or select a different state directory. |
| `command not found` | Request the package with `--packages` and check its executable name. A host `nix shell` does not pass its `PATH` through. |
| `could not provision pinned Nix package` | Read the preceding Nix error. Check the package name, host Nix access and whether local builds are allowed. |
| A client cannot reach a server | Match the directory, state, group flag and name. The host browser cannot reach a private group directly. |
