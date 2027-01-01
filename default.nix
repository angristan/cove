# Keep the compiler and standard library out of the sandbox runtime closure.
{
  nixpkgs ? (
    builtins.fetchTree (builtins.fromJSON (builtins.readFile ./flake.lock)).nodes.nixpkgs.locked
  ),
  # Preserve the original default for pure imports without a system argument.
  system ? builtins.currentSystem or "x86_64-linux",
  smoke ? false,
}:
let
  inherit (import ./nix/runtime.nix { inherit nixpkgs system; }) pkgs runtime;
  name = if smoke then "dogrun-smoke" else "dogrun";
  sources = if smoke then ./tests else ./src;
  locked = (builtins.fromJSON (builtins.readFile ./flake.lock)).nodes.nixpkgs.locked;
  # A caller's own Nixpkgs can embed a different loader path in the compiler.
  verifyArm = system == "aarch64-linux" && (nixpkgs.rev or null) == locked.rev;
  bloodNix = builtins.fetchTarball {
    url = "https://codeload.github.com/grisetio/blood-nix/tar.gz/82264fca885bc695f2dcfacbdfcfebef2db07d31";
    sha256 = "sha256-jQdJH9CNrc8GHK0+EyHDFTrs3yAYjMIsMegnKlPcOo0=";
  };
  blood = (import bloodNix { inherit pkgs; }).blood.override {
    callPackage =
      path: args:
      let
        package = pkgs.callPackage path args;
      in
      if baseNameOf path == "unwrapped.nix" then
        package.overrideAttrs (
          old:
          {
            BLOOD_OFFLINE = "1";
            preInstall = "export BLOOD_JOBS=$NIX_BUILD_CORES";
          }
          // pkgs.lib.optionalAttrs verifyArm {
            # Verify the patched compiler before it rebuilds the standard library.
            installPhase =
              let
                patch = ''autoPatchelf "$libexec/blood" "$libexec/blood-dev"'';
              in
              assert pkgs.lib.hasInfix patch old.installPhase;
              pkgs.lib.replaceString patch ''
                ${patch}
                (cd "$libexec" && sha256sum --check --strict ${./nix/blood-arm64.sha256})
              '' old.installPhase;
          }
        )
      else
        package;
  };
in
assert blood.version == "0.0.30";
assert builtins.elem system [
  "x86_64-linux"
  "aarch64-linux"
];
pkgs.runCommand name
  {
    meta.mainProgram = name;
    passthru = { inherit blood; };
    nativeBuildInputs = [ blood ];
    BLOOD_OFFLINE = "1";
    BLOOD_TOOLCHAIN = "local";
    BLOOD_DIRECT_LD = "0";
    src = pkgs.lib.fileset.toSource {
      root = sources;
      fileset = pkgs.lib.fileset.fileFilter (f: f.hasExt "blood") sources;
    };
    paths = if smoke then null else pkgs.replaceVars ./src/config.blood runtime;
  }
  (
    ''
      export HOME=$TMPDIR BLOOD_DB=$TMPDIR/db BLOOD_JOBS=$NIX_BUILD_CORES
      cp -r "$src" project
      chmod -R u+w project
      cd project
    ''
    + pkgs.lib.optionalString (!smoke) ''
      cp "$paths" config.blood
      blood test --engine native
    ''
    + ''
      blood check
      blood lint
      mkdir -p "$out/bin"
      blood build --release -o "$out/bin/${name}"
    ''
  )
