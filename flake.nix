{
  description = "Run a command in a Linux sandbox with tools from Nix";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

  outputs = { self, nixpkgs, ... }: {
    packages.x86_64-linux.default = import ./. { inherit nixpkgs; };
    packages.x86_64-linux.smoke = import ./. {
      inherit nixpkgs;
      smoke = true;
    };
    checks.x86_64-linux.smoke = self.packages.x86_64-linux.smoke;
  };
}
