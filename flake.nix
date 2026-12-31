{
  description = "Run a command in a Linux sandbox with tools from Nix";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

  outputs =
    { self, nixpkgs, ... }:
    let
      eachSystem = nixpkgs.lib.genAttrs [
        "x86_64-linux"
        "aarch64-linux"
      ];
    in
    {
      packages = eachSystem (
        system:
        {
          default = self.packages.${system}.dogrun;
          dogrun = import ./. { inherit nixpkgs system; };
          smoke = import ./. {
            inherit nixpkgs system;
            smoke = true;
          };
        }
        // nixpkgs.lib.optionalAttrs (system == "x86_64-linux") {
          integration = import ./nix/integration.nix {
            inherit nixpkgs;
            inherit (self.packages.${system}) dogrun smoke;
          };
          # Let Nix prepare the VM while it builds the native checks.
          ci = nixpkgs.legacyPackages.${system}.linkFarm "dogrun-ci" (
            self.checks.${system} // { inherit (self.packages.${system}) integration; }
          );
        }
      );
      checks = eachSystem (
        system:
        {
          inherit (self.packages.${system}) dogrun smoke;
        }
        // nixpkgs.lib.optionalAttrs (system == "x86_64-linux") {
          repository =
            let
              pkgs = nixpkgs.legacyPackages.${system};
            in
            pkgs.runCommand "dogrun-repository"
              {
                nativeBuildInputs = [
                  pkgs.cacert
                  pkgs.actionlint
                  pkgs.lychee
                ];
              }
              ''
                cd ${self}
                actionlint .github/workflows/*.yml
                lychee --offline --include-fragments README.md docs/*.md
                touch "$out"
              '';
        }
      );
    };
}
