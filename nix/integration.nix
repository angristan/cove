# CI needs a recent Landlock ABI regardless of the runner's kernel.
{
  nixpkgs,
  dogrun,
  smoke,
}:
let
  system = "x86_64-linux";
  pkgs = nixpkgs.legacyPackages.${system};
  guest = nixpkgs.lib.nixosSystem {
    modules = [
      "${nixpkgs}/nixos/modules/virtualisation/qemu-vm.nix"
      "${nixpkgs}/nixos/modules/profiles/minimal.nix"
      ({ lib, ... }: {
        nixpkgs.hostPlatform = system;
        system = {
          stateVersion = "26.11";
          # This diskless guest boots once and never installs or switches systems.
          disableInstallerTools = true;
          switch.enable = false;
        };
        boot = {
          loader.grub.enable = false;
          kernelPackages = pkgs.linuxPackages_latest;
          kernelModules = [ "dummy" ];
        };
        virtualisation = {
          graphics = false;
          diskImage = null;
          cores = 4;
          memorySize = 4096;
          qemu.forceAccel = true;
          qemu.networkingOptions = lib.mkForce [ "-nic none" ];
          # Register the fixtures in the guest Nix database. Dogrun still
          # resolves each tool and creates its own roots and manifests.
          additionalPaths = with pkgs; [
            nodejs
            pnpm_11
            bun
            uv
            (import ./package.nix {
              inherit nixpkgs system;
              name = "python3";
              pythonModules = "jinja2,pillow,pygments";
            })
            ruby
            jekyll
            patchelf
            llvmPackages.clang
            cargo
            rustc
            go
            playwright-driver.browsers
            playwright-test
          ];
        };
        users.users.tester.isNormalUser = true;
        systemd.services.dogrun-test = {
          wantedBy = [ "multi-user.target" ];
          after = [ "nix-daemon.socket" ];
          path = [
            pkgs.bash
            pkgs.coreutils
          ];
          unitConfig = {
            SuccessAction = "poweroff";
            FailureAction = "poweroff";
          };
          serviceConfig = {
            Type = "oneshot";
            User = "tester";
            StandardOutput = "journal+console";
            ExecStart = "${smoke}/bin/dogrun-smoke ${dogrun}/bin/dogrun --toolchains";
            ExecStartPost = "${pkgs.coreutils}/bin/echo DOGRUN_SUITE_PASSED";
          };
        };
      })
    ];
  };
in
pkgs.runCommand "dogrun-integration" { requiredSystemFeatures = [ "kvm" ]; } ''
  set -o pipefail
  timeout 20m ${guest.config.system.build.vm}/bin/run-*-vm | tee console
  grep -aFq DOGRUN_SUITE_PASSED console
  touch "$out"
''
