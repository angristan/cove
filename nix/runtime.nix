{ nixpkgs, system }:
let
  pkgs = import nixpkgs {
    inherit system;
    config = { };
    overlays = [ ];
  };
  tools = with pkgs; [
    bash
    coreutils
    gnugrep
    gnused
    gawk
    findutils
    diffutils
    gnutar
    gzip
    cacert
  ];
in
{
  inherit pkgs;
  runtime = {
    ETC = pkgs.runCommand "sandbox-etc" { } ''
      mkdir -p "$out/ssl/certs"
      printf 'dev:x:1000:1000::/home/dev:/bin/bash\n' > "$out/passwd"
      printf 'dev:x:1000:\n' > "$out/group"
      printf '127.0.0.1 localhost sandbox\n::1 localhost\n' > "$out/hosts"
      ln -s ${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt "$out/ssl/certs/ca-certificates.crt"
    '';
    BASE = pkgs.writeClosure tools;
    BINS = pkgs.lib.makeBinPath tools;
    BASH_BIN = "${pkgs.bash}/bin/bash";
    # Headless Chromium needs the same fontconfig file as the full browser.
    BROWSER_FONTS = pkgs.makeFontsConf { fontDirectories = [ ]; };
    LOADER = pkgs.stdenv.cc.bintools.dynamicLinker;
    INTERPRETER =
      if pkgs.stdenv.hostPlatform.isAarch64 then
        "/lib/ld-linux-aarch64.so.1"
      else
        "/lib64/ld-linux-x86-64.so.2";
    ENV_BIN = "${pkgs.coreutils}/bin/env";
    COREUTILS = "${pkgs.coreutils}/bin";
    FIND = "${pkgs.findutils}/bin/find";
    CERT = "${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt";
    IP = "${pkgs.iproute2}/bin/ip";
    BWRAP = "${pkgs.bubblewrap}/bin/bwrap";
    NIX_BIN = "${pkgs.nix}/bin";
    NIXPKGS = nixpkgs.outPath;
    # Include the target system in the recipe used to key tool manifests.
    PACKAGE = pkgs.replaceVars ./package.nix { inherit system; };
    SOCAT = "${pkgs.socat}/bin/socat";
    RELAY = pkgs.writeClosure [ pkgs.socat ];
  };
}
