<!-- Bilingual pair: docker-usage-pattern.en.md -->

`da-tools` 是容器映像，不是可以安裝的執行檔。先把這個函式貼進 `~/.bashrc`，文件裡的 `da-tools <command>` 就能照抄：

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

CI 與 `#!/bin/sh` 腳本讀不到這個函式，請寫完整指令：

```bash
docker run --rm --network=host --user "$(id -u):$(id -g)" \
  -v "$(pwd):/workspace" -w /workspace \
  ghcr.io/vencil/da-tools:v0.0.0-dev <command> [flags]
```

- **在你的 repo 根目錄執行。** 容器只看得到目前的目錄，`conf.d/` 這類相對路徑從這裡算起。
- **不要拿掉 `--user`。** 少了它，會寫檔的指令沒有權限寫進你的目錄。
- 文件說某個功能需要比 v2.9.0 新的映像時，要把上面的版號換成新版。 <!-- image-caveat: v2.9.0 -->
