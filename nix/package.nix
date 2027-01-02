# The caller validates each attribute path and passes names as data.
{
  nixpkgs,
  name,
  pythonModules ? "",
  system ? "@system@",
}:
let
  pkgs = import nixpkgs {
    inherit system;
    config = { };
    overlays = [ ];
  };
  aliases = {
    pnpm = pkgs.pnpm_11;
    git = pkgs.gitMinimal;
    playwright-browsers = pkgs.playwright-driver.browsers;
  };
  python = pkgs.python3.withPackages (
    ps: map (module: ps.${module}) (pkgs.lib.splitString "," pythonModules)
  );
  pkg =
    if name == "python3" && pythonModules != "" then
      python.override {
        # Keep module commands at their own PATH positions. The default
        # environment also wraps commands from transitive dependencies.
        postBuild = ''
          shopt -s dotglob
          for program in "$out"/bin/*; do
            if [[ ! -e "${pkgs.python3}/bin/''${program##*/}" ]]; then
              rm -f -- "$program"
            fi
          done
        '';
      }
    else
      aliases.${name} or (pkgs.lib.getAttrFromPath (pkgs.lib.splitString "." name) pkgs);
in
assert pkgs.lib.isDerivation pkg;
pkgs.lib.getBin pkg
