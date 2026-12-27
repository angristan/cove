# The caller supplies a validated dotted attribute path as a string.
{ nixpkgs, name }:
let
  pkgs = import nixpkgs {
    system = "@system@";
    config = { };
    overlays = [ ];
  };
  aliases = {
    pnpm = pkgs.pnpm_11;
    git = pkgs.gitMinimal;
    playwright-browsers = pkgs.playwright-driver.browsers;
  };
  pkg = aliases.${name} or (pkgs.lib.getAttrFromPath (pkgs.lib.splitString "." name) pkgs);
in
assert pkgs.lib.isDerivation pkg;
pkgs.lib.getBin pkg
