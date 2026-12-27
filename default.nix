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
  bloodNix = builtins.fetchTarball {
    url = "https://codeload.github.com/grisetio/blood-nix/tar.gz/ce933903670d402ed4b2dcd1040fa4c2501c8c09";
    sha256 = "sha256-t3n9tYW7bHJ3ZwA9OkbWI+EG/zG1sIAizRPB30V/Keo=";
  };
  blood = (import bloodNix { inherit pkgs; }).blood.override {
    callPackage =
      path: args:
      let
        package = pkgs.callPackage path args;
      in
      if baseNameOf path == "unwrapped.nix" then
        package.overrideAttrs {
          BLOOD_OFFLINE = "1";
          BLOOD_DAEMON = "0";
          preInstall = "export BLOOD_JOBS=$NIX_BUILD_CORES";
        }
      else
        package;
  };
in
assert blood.version == "0.0.25";
assert builtins.elem system [
  "x86_64-linux"
  "aarch64-linux"
];
pkgs.runCommand name
  {
    meta.mainProgram = name;
    nativeBuildInputs = [ blood ];
    BLOOD_OFFLINE = "1";
    BLOOD_DAEMON = "0";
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
