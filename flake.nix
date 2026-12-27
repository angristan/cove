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
      packages = eachSystem (system: {
        default = self.packages.${system}.dogrun;
        dogrun = import ./. { inherit nixpkgs system; };
        smoke = import ./. {
          inherit nixpkgs system;
          smoke = true;
        };
      });
      checks = eachSystem (system: {
        inherit (self.packages.${system}) smoke;
      });
    };
}
