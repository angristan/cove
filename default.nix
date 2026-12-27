# Keep the compiler and standard library out of the sandbox runtime closure.
{
  nixpkgs ? (
    builtins.fetchTree (builtins.fromJSON (builtins.readFile ./flake.lock)).nodes.nixpkgs.locked
  ),
}:
let
  inherit (import ./nix/runtime.nix { inherit nixpkgs; }) pkgs runtime;
  bloodNix = builtins.fetchTarball {
    url = "https://codeload.github.com/grisetio/blood-nix/tar.gz/2fc168fc7611d011ecacc20c7e6a6d3ed063c89d";
    sha256 = "sha256-rFxUX2vnhxBxir5emSfFzsl7OulWr1fCm47GN60twWY=";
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
assert blood.version == "0.0.23";
assert pkgs.stdenv.hostPlatform.system == "x86_64-linux";
pkgs.runCommand "cove"
  {
    meta.mainProgram = "cove";
    nativeBuildInputs = [ blood pkgs.stdenv.cc ];
    BLOOD_OFFLINE = "1";
    BLOOD_DAEMON = "0";
    BLOOD_TOOLCHAIN = "local";
    BLOOD_DIRECT_LD = "0";
    src = pkgs.lib.fileset.toSource {
      root = ./src;
      fileset = pkgs.lib.fileset.fileFilter (f: f.hasExt "blood" || f.hasExt "c") ./src;
    };
    paths = pkgs.replaceVars ./src/config.blood runtime;
  }
  ''
    export HOME=$TMPDIR BLOOD_DB=$TMPDIR/db BLOOD_JOBS=$NIX_BUILD_CORES
    cp -r "$src" project
    chmod -R u+w project
    cd project
    cp "$paths" config.blood
    cc -Wall -Wextra -Werror -UNDEBUG proxy.c ${./tests/dial.c} \
      -Wl,--wrap=getaddrinfo,--wrap=setsockopt,--wrap=connect -o "$TMPDIR/test-dial"
    "$TMPDIR/test-dial"
    blood test --engine native
    blood check
    blood lint
    mkdir -p "$out/bin"
    blood build --release -o "$out/bin/cove"
  ''
