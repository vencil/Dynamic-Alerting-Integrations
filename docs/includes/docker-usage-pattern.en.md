<!-- Bilingual pair: docker-usage-pattern.md -->

`da-tools` is a container image, not an executable you install. Paste this function into `~/.bashrc` first, and every `da-tools <command>` in these docs can be copied as is:

```bash
da-tools() {
  local tty=()
  [ -t 0 ] && [ -t 1 ] && tty=(-t)
  docker run --rm -i "${tty[@]}" --network=host \
    --user "$(id -u):$(id -g)" \
    -v "$(pwd):/workspace" -w /workspace \
    ghcr.io/vencil/da-tools:v0.0.0-dev "$@"
}
```

CI and `#!/bin/sh` scripts do not see that function; write the full command there:

```bash
docker run --rm --network=host --user "$(id -u):$(id -g)" \
  -v "$(pwd):/workspace" -w /workspace \
  ghcr.io/vencil/da-tools:v0.0.0-dev <command> [flags]
```

- **Run it from the root of your repository.** The container sees only the current directory, and relative paths such as `conf.d/` start there.
- **Keep `--user`.** Without it, commands that write files have no permission to write to your directory.
- Where the docs say something needs an image newer than v2.9.0, change the version above to the newer one. <!-- image-caveat: v2.9.0 -->
