# runc-seccomp (linux/arm64 glibc) — Debian 客体用 companion 包

给 AVF Debian 客体用的 runc 1.5.3，**带 libseccomp**（Docker 默认 seccomp profile 可用）。
不是 Termux 包：glibc 目标，必须装进 Debian 客体，不能装进 `$PREFIX`。

## 为什么要这个包

12-13 首次构建 runc 时手敲 `go build` 没带 `-tags seccomp`，runc 的
`libcontainer/seccomp/seccomp_linux.go` 是 `//go:build cgo && seccomp`，Makefile 默认
BUILDTAGS 里有这个 tag，但绕过 Makefile 就漏了——编进去的是 `seccomp_unsupported.go` 存根。
表现是 `docker run` 报 `runc create failed: ... seccomp: config provided but seccomp not supported`。
客体内核 `CONFIG_SECCOMP=y`、`actions_avail` 有 7 个动作，不是内核问题。

## 构建（Termux 宿主，clang 交叉，不需要 zig）

```bash
cd ~/src/docker-avf
bash scripts/build-runc-llvm.sh     # → out/runc-linux-arm64-seccomp-llvm
bash scripts/build-runc-deb.sh      # → out/runc-seccomp_1.5.3-1_arm64.deb + .sha256
```

`build-runc-llvm.sh` 需要一个 Debian trixie arm64 sysroot（libc6、libc6-dev、
linux-libc-dev、libgcc-14-dev、libseccomp-dev 五个 `.deb` 用 `dpkg-deb -x` 解到
`$RUNC_SYSROOT`，`root/lib -> usr/lib` 软链要手动补——glibc 的 `libc.so` ld 脚本写死了
`/lib/aarch64-linux-gnu/`，而 `dpkg-deb -x` 不还原 `/lib` 软链）。另外 clang 会按
`aarch64-unknown-linux-gnu` 找 `libclang_rt.builtins.a`，Termux 只装了 android 目标的，
软链一个过去即可（builtins 是纯指令助手，与 libc 无关）。

## 验收

`acceptance/l10deb.py` + `l10-deb-guest.sh`：客体里先确认旧 runc + 默认 profile 失败（负控），
再 `sha256sum -c` + `dpkg -i` 装 deb，确认 `/usr/local/bin/runc` 变成新版，然后默认 profile
跑前台容器（`Seccomp: 2`、`Seccomp_filters: 1`）、sha256 回读、detached/exec/stop。14 项全过才 PASS。
