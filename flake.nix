{
  description = "Run a command in a Linux sandbox with tools from Nix";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

  outputs = { nixpkgs, ... }: {
    packages.x86_64-linux.default = import ./. { inherit nixpkgs; };
  };
}
