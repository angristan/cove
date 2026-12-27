# The caller supplies one validated top-level attribute as data.
{ nixpkgs, name }:
let
  pkgs = import nixpkgs {
    config = { };
    overlays = [ ];
  };
  aliases = {
    pnpm = pkgs.pnpm_11;
    git = pkgs.gitMinimal;
    playwright-browsers = pkgs.playwright-driver.browsers;
  };
  pkg = aliases.${name} or (builtins.getAttr name pkgs);
in
assert pkgs.lib.isDerivation pkg;
pkgs.lib.getBin pkg
