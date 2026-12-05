{
  description = "opencode-wrapped: your OpenCode usage, locally";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
      each = f: nixpkgs.lib.genAttrs systems
        (system: f { inherit system; pkgs = nixpkgs.legacyPackages.${system}; });
    in
    {
      packages = each ({ pkgs, ... }:
        let
          wrapped = pkgs.stdenvNoCC.mkDerivation {
            pname = "opencode-wrapped";
            version = "0.1.0";
            src = self;
            nativeBuildInputs = [ pkgs.makeWrapper ];

            # Name every runtime asset. Nothing is installed into Python; the
            # interpreter and the stdlib are all this program needs.
            installPhase = ''
              mkdir -p $out/share/opencode-wrapped $out/bin
              cp -r wrapped.py src sql contract.json $out/share/opencode-wrapped/
              install -Dm644 LICENSE $out/share/doc/opencode-wrapped/LICENSE
              makeWrapper ${pkgs.python3}/bin/python3 $out/bin/opencode-wrapped \
                --add-flags "$out/share/opencode-wrapped/wrapped.py"
            '';

            meta = {
              description = "A year-in-review for OpenCode: a shareable card and HTML page from the local store";
              license = pkgs.lib.licenses.mit;
              mainProgram = "opencode-wrapped";
              platforms = pkgs.lib.platforms.all;
            };
          };
          # The card command drives a browser. Keep the default package lean and
          # put Chromium on PATH only in this app, so a text report does not pull
          # a browser closure.
          card = pkgs.writeShellApplication {
            name = "opencode-wrapped-card";
            runtimeInputs = pkgs.lib.optional pkgs.stdenv.isLinux pkgs.chromium;
            text = ''
              exec ${wrapped}/bin/opencode-wrapped card "$@"
            '';
          };

          # Lean: no browser closure. Renders the page and hands it to the
          # default browser; the page has Download PNG and Copy PNG.
          open = pkgs.writeShellApplication {
            name = "opencode-wrapped-open";
            text = ''
              exec ${wrapped}/bin/opencode-wrapped html --share --open "$@"
            '';
          };
        in
        {
          default = wrapped;
          opencode-wrapped = wrapped;
          inherit card open;
        });

      apps = each ({ system, pkgs }:
        let
          program = "${self.packages.${system}.default}/bin/opencode-wrapped";
        in
        {
          default = {
            type = "app";
            inherit program;
            meta.description = "Your OpenCode year, locally";
          };
          card = {
            type = "app";
            program = "${self.packages.${system}.card}/bin/opencode-wrapped-card";
            meta.description = "Write the share card as a 1200x675 PNG";
          };
          open = {
            type = "app";
            program = "${self.packages.${system}.open}/bin/opencode-wrapped-open";
            meta.description = "Open the report; download or copy the card there";
          };
        });

      devShells = each ({ pkgs, ... }: {
        default = pkgs.mkShell {
          packages = [ pkgs.python3 pkgs.sqlite pkgs.ruff ];
        };
      });
    };
}
