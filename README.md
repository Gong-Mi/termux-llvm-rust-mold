# termux-llvm-rust-mold

Termux（aarch64）自举工具链**统一单包**：一个 `.deb` 同时提供 LLVM、Rust、mold 和 Android NDK。

| 组件 | 版本 | 说明 |
|---|---|---|
| LLVM / Clang / LLD / MLIR / compiler-rt | 24.0.0git (`f119696045a4`) | PGO 构建；运行时使用包内 `libLLVM.so.24.0git` |
| Rust | 1.102.0-nightly (`1a70eb840`) | stage2 自举；Rust 与 LLVM 24 同包发布 |
| mold | 3.0.0 (`84882dc`) | MIT；`mold` + `ld.mold`；带 Termux TLS 补丁（见 patches/0005） |
| Android NDK | 30.0.15729638-beta2 | 并入主包；旧拆分包 `llvm-rust-system-ndk` 不再单独安装 |

包名 `llvm-rust-system`，版本 `24.0.0git+rust1.102.0+mold3.0.0-24`，`Architecture: aarch64`。
下载 **约 1.31 GiB**（1,410,845,530 B），control 的 `Installed-Size` 为 6,598,278 KiB（约 6.29 GiB）。

安装时**替换**官方包：`clang`、`lld`、`llvm`、`libllvm`、`rust`、`libcompiler-rt`、`mold`，并替换旧拆分包 `llvm-rust-system-ndk`（control 声明 `Conflicts/Replaces/Provides`）。这不是 Termux 官方仓库的包。

---

## 安装

- 现在只下载/安装一个 `llvm-rust-system_..._aarch64.deb`；NDK 30.0.15729638-beta2 已合并在主包里，不要再另找 `llvm-rust-system-ndk` asset。
- 推荐使用安装脚本（只下载一个匹配 `llvm-rust-system_*_aarch64.deb` 的主包 asset，不取 `-ndk` asset；下载 `.sha256` 并校验后用 apt 安装）：

```bash
curl -fsSL https://raw.githubusercontent.com/Gong-Mi/termux-llvm-rust-mold/main/install.sh | bash
```

手动安装示例（以 `-24` 为例）：

```bash
DEB=llvm-rust-system_24.0.0git+rust1.102.0+mold3.0.0-24_aarch64.deb
BASE=https://github.com/Gong-Mi/termux-llvm-rust-mold/releases/download/v24.0.0git-rust1.102.0-mold3.0.0-24
curl -LO "$BASE/$DEB"
curl -LO "$BASE/$DEB.sha256"
sha256sum -c "$DEB.sha256"       # .sha256 用 basename 形式
apt install -y "./$DEB"           # apt 按 Conflicts/Replaces 自动移除旧 llvm-rust-system-ndk
```

安装后核对：

```bash
dpkg -V llvm-rust-system          # 无输出 = 文件与包记录一致
dpkg -l llvm-rust-system | tail -1
clang --version | head -1         # clang version 24.0.0git
rustc -vV | grep -E '^(rustc |LLVM version:)'
                                  # rustc 1.102.0-nightly / LLVM version: 24.0.0
mold --version                    # mold 3.0.0
ls "$PREFIX/share/doc/llvm-rust-system/copyright"
```

## 卸载 / 回滚

```bash
apt remove llvm-rust-system
apt install clang lld llvm libllvm rust libcompiler-rt mold   # 装回官方工具链包
```

NDK 已随 `llvm-rust-system` 主包安装；卸载时随主包一并移除，无需再对本包执行单独的 NDK 安装/卸载步骤。安装主包时被替换的旧 `llvm-rust-system-ndk` 不会因为卸载主包而自动恢复。

本仓库另有一个 release `rollback-official-21.1.8`（标记为 Pre-release，避免抢占
latest 指针），里面是官方仓库当时的 6 个 `.deb`
（`clang` / `lld` / `llvm` / `libllvm` / `libcompiler-rt` 21.1.8-3 与 `rust` 1.98.1），
断网或官方源不可用时可直接回滚：

```bash
BASE=https://github.com/Gong-Mi/termux-llvm-rust-mold/releases/download/rollback-official-21.1.8
curl -LO $BASE/sha256sums.txt
for f in clang lld llvm libllvm libcompiler-rt; do curl -LO $BASE/${f}_21.1.8-3_aarch64.deb; done
curl -LO $BASE/rust_1.98.1_aarch64.deb
sha256sum -c sha256sums.txt
apt remove llvm-rust-system
dpkg -i clang_21.1.8-3_aarch64.deb lld_21.1.8-3_aarch64.deb llvm_21.1.8-3_aarch64.deb \
        libllvm_21.1.8-3_aarch64.deb libcompiler-rt_21.1.8-3_aarch64.deb rust_1.98.1_aarch64.deb
```

## 仓库内容

```
install.sh                  一键安装（取最新 release + sha256 校验 + apt install）
tools/verify-release.sh     发布验货：结构/清单/许可/断链/跨ABI/LTO 件 + 可选解包校验与冒烟
tools/test-publish-chain.sh 发布链路回归测试（.sha256 形状、install.sh 校验逻辑）
tools/publish-release.sh    发布新版本：<deb> → tag + release + asset + 远端核对
tools/prune-releases.sh     只保留最近 N 个版本 release，旧的连 tag 一起删
packaging/repack-with-license.sh  在已有 .deb 数据层上注入 share/doc 许可、升版本号
packaging/copyright         随包安装的许可/来源文件（DEP-5 格式）
packaging/patches/          本包用到的 LLVM 补丁 + Termux 官方 rpath 补丁（见下）
```

## 打包环境与硬链接（Android 限制）

`dpkg-deb`/`tar` 的归档格式本身支持硬链接成员，解包时也会还原它们；但这只是“能解开”，
不是本仓库的打包手段。本项目的构建、组装和验收环境同样在 Android/Termux 内：

- 创建硬链接在这套环境里受限（通常需要 su，且受 SELinux、项目配额、FUSE/sdcardfs 与
  同文件系统约束影响），不能作为默认的去重或省空间方法；
- 硬链接共享 inode：后续任何一方修改都会影响另一份，`dpkg --verify`、md5 清单和清理
  归属都会变成糊涂账；
- 因此打包流程只允许 **复制** 或 **软链接**：
  - 需要两个视图（组装树与验收树）时各复制一份，验收结束立即删除；
  - 软链接只用于包内语义明确的别名，目标必须在包内或已声明依赖的前缀路径内；
  - 证据保留用 `.deb` + `.sha256` + md5 清单/日志/回执，或压缩归档，不保留整棵解包树。

结论：包格式兼容硬链接 ≠ 打包时使用硬链接。不要把硬链接当作本仓库的默认优化。

## Vulkan GPU 自检与 llama.cpp 原生配置

包内提供 Vulkan FP16、INT8 与协作矩阵自检；在已验证设备上，对 Mali 的六组规格做过 GPU/CPU 数值对拍。先运行：

```bash
llvm-vulkan-matrix-check
```

该检查需要可见的 Vulkan 1.3 GPU 及所需扩展/内存能力，不安装或修改 GPU 驱动。退出码：`0` 全部已覆盖计算通过，`1` 数值不匹配，`77` 设备未提供某项所需能力/规格未覆盖，`2` 初始化或 Vulkan API 错误。更多限制见 `$PREFIX/share/doc/llvm-rust-system/VULKAN-LLAMA.txt`。

用包内工具为本机 Termux 构建目录配置 llama.cpp（不是 NDK 交叉构建；配置过程不下载模型或源码）：

```bash
llvm-llama-vulkan-configure /path/to/llama.cpp /path/to/llama-vulkan-build
cmake --build /path/to/llama-vulkan-build --target llama-cli llama-bench -j1
```

源码目录需是 llama.cpp 树，构建目录必须独立且位于 `$PREFIX` 之外。helper 使用包内 Clang 和 Termux 的 CMake/Ninja、`glslc`、Vulkan headers 与 Android Vulkan loader。

## 支持哪些 CPU 编译目标（重要）

**clang / clang++ 现在是全目标构建**（`LLVM_TARGETS_TO_BUILD=all`，`clang --print-targets` = **52 个**注册目标），
由本包自身源码构建并正规 install（rpath 由 CMake 写为 `$ORIGIN/../lib`）。

`--target=` 只编译（`-c`）实测（2026-10-05，`-9`/`-10`）：

| 目标 | 只编译 | 链接可执行 | 本机运行 |
|---|---|---|---|
| `aarch64-linux-android30`（默认） | ✅ | ✅ | ✅ |
| `armv7a-linux-androideabi24/30` | ✅ ELF32 ARM | ✅ ELF32 ARM PIE | ❌ 本机 `abilist32` 为空（Android 17 已去 32 位） |
| `i686-linux-android30` | ✅ ELF32 i386 | ✅ ELF32 i386 PIE | ❌ 非本机架构 |
| `x86_64-linux-android30` | ✅ ELF64 x86-64 | ✅ ELF64 x86-64 PIE | ❌ 非本机架构 |
| `riscv64-linux-android30` | ✅ ELF64 RISC-V | ❌ 缺该 ABI 的 sysroot（Termux 多 ABI 包只含 4 个 ABI） | — |
| `wasm32-unknown-unknown` | ✅ | — | — |
| `amdgcn-amd-amdhsa` | ✅ | — | — |

**跨 ABI 链接靠 Termux 自己的多 ABI 依赖**（不需要重新编译 clang）：

```bash
pkg install ndk-multilib ndk-multilib-native-static ndk-multilib-native-stubs
```

它们把各 ABI 的 sysroot 件装到 **`$PREFIX/<triple>/lib`**（`libc.so`/`libunwind.a`/`crtbegin_*`/`libc++_shared.so` 共 27 项 × 4 个 ABI），
而本包 clang 的驱动补丁本来就在搜这个路径（`$SysRoot/usr/<triple>/lib`），所以装完即生效。
各 ABI 的 compiler-rt **builtins** 也要一起带（`lib/clang/24/lib/linux/libclang_rt.builtins-<arch>-android.a`）——
缺了它们 `--target=armv7a-...` 只编译能过、**链接会报 `cannot open ...libclang_rt.builtins.a`**（`-3` 就是这种状态）。
`riscv64` 因该包不含 riscv64 目录，只能编译、不能链接。

**AArch64 上可用的 -mcpu/-mtune**（`clang --print-supported-cpus`）：apple-a7..a19/m1..m5/s4..s10 全系、
cortex-a32~a78c/a510~a725/x1~x925/r82/r82ae、neoverse-e1/n1~n3/v1~v3(ae)、oryon-1、thunderx/t99/t110/xt81~88、
ampere1(a/b/c)、a64fx、fujitsu-monaka、grace、gb10、exynos-m3~m5、kryo、falkor、carmel、tsv110、cyclone、
olympus、rigel、saphira、cobalt-100、armagicpu、c1-nano/premium/pro/ultra、generic、native。

通用命令：`clang --print-targets`、`clang --print-supported-cpus`。

## 已知缺口（与官方 clang 的差异）

**C++ 链接出的可执行文件默认不带 `$PREFIX/lib` 的 rpath**，直接运行会报：

```
CANNOT LINK EXECUTABLE "./a.out": library "libc++_shared.so" not found: needed by main executable
```

原因：本包只移植了 Termux 的 `-lc++_shared` 补丁，没移植 Termux 官方的
`clang-lib-Driver-ToolChains-Linux.cpp.patch`（它在 Android 目标上默认加
`-rpath=$PREFIX/lib`，并带 `-ftermux-rpath/-fno-termux-rpath` 开关）。
补丁已放在 `packaging/patches/0004-termux-clang-rpath.patch`，下个版本补进 clang。

现在绕过（两种都实测有效）：

```bash
clang++ -O2 -Wl,-rpath,$PREFIX/lib hello.cpp -o hello && ./hello
LD_LIBRARY_PATH=$PREFIX/lib ./hello
```

不受影响：C 程序（libc/libm 在 `/system/lib64`）、`rustc`/`cargo`（Rust 侧 link-args 自带 rpath）、
包内自带工具（`clang`/`llvm-*`/`mold` 的 RUNPATH 是 `$ORIGIN/../lib`）。

## 为什么自己做

- Termux 官方仓库的 `llvm`/`clang` 是 release 构型，没有 PGO；自行构建可用 `-fprofile-use` 拿到本机热点。
- Rust 官方不提供可在 `aarch64-linux-android` 宿主上直接用的 stage0 预编译产物，aarch64 上的 rustc 只能本地自举（本包走的是 stage2）。
- mold 与 LLVM 版本需要联动（LTO 需要匹配的 `LLVMgold.so`）；LLVM/Rust/mold 工具链与 NDK 现在合并在同一个包里，避免分包错配。

## 构建来源（可复现性）

| 组件 | 上游 | commit / 版本 |
|---|---|---|
| LLVM/Clang/LLD/MLIR/compiler-rt 24.0.0git | https://github.com/llvm/llvm-project | `f119696045a45cd91fe68b0b659928f1879e21e0` |
| Rust 1.102.0-nightly | https://github.com/rust-lang/rust | `1a70eb840fb8121ed6a80998b2c2d229a4db001a` |
| mold 3.0.0 | https://github.com/rui314/mold | `84882dcf3a014be860bdbb0bacf01c02477f4825` |
| Android NDK | Android NDK 发行版 | `30.0.15729638-beta2`（provenance 记录发行版本） |

`-24` 的来源与版本记录见包内 `share/doc/llvm-rust-system/provenance.json`；其中包括 LLVM、Rust、mold 的完整 commit，以及合入的 NDK 发行版本。

附加的 Termux 兼容补丁（4 个）：

1. `lld` TLS 对齐（Android Bionic 要求 TLS `p_align=64`，AArch64 默认 8）
2. `clang` 在 Android 目标上用 `-lc++_shared` 而不是 `-lc++`（`clang/lib/Driver/ToolChain.cpp`）
3. ARM NEON f16mm 例外（当前为空补丁，占位）
4. `mold` TLS 对齐（同 1 的 mold 侧对应；`packaging/patches/0005-mold-tls-p2align-arm64.patch`，floor SHF_TLS 输出节 p2align≥6）。`-3` 之前包内 mold 二进制未带此补丁，mold 链接的 TLS 可执行文件运行即 abort（"TLS segment is underaligned"）；`-3` 起修复。

其它已知处理：
- LLVM 工具 RUNPATH 统一为 `$ORIGIN/../lib`（clang/libLLVM），避免构建树路径泄漏；
- 链接器脚本（cmake 生成的 `libc++.so` 文本文件）换成真实符号链接；
- Rust `librustc_driver.so` 的 SONAME 用 patchelf 修正为文件名（Android linker 按文件名解析 `NEEDED`，没有 ldconfig）；

### 构建配方

逐步复现这套工具链的配方（三树 PGO、设备上**原生** rust stage2、mold 的 Cortex-A53 843419 实现、
打包与装后验收，以及一路踩过的坑）见：

- `packaging/BUILD.md` —— 配方正文（随本包发布在 `share/doc/llvm-rust-system/BUILD.md`）
- `skills/termux-llvm-bootstrap/` —— 对应的 agent 技能（`references/` + `scripts/` + `templates/`）
- `build-rust.sh`、`build-mold.sh`、`build-mold-selfhosted.sh`、`build-deb-rust.sh`、`packaging/repack-mold.sh` —— 可执行脚本
- `bootstrap.toml`、`packaging/apply-rust-patches.py`、`packaging/rust-patches/` —— rust 侧配置与补丁序列

包内包含 Rust 源码目录：`lib/rustlib/src/rust` 与 `lib/rustlib/rustc-src/rust`；在 `-24` 解包件中它们是实际目录，不是指向构建机的绝对软链。`rustc_private` 相关文件仍随包提供。`libLLVM` 为全目标构建，clang 与 rustc 共用 LLVM 24。

## 兼容性与风险

- 仅 **aarch64**（arm64）Termux，`$PREFIX=/data/data/com.termux/files/usr`，clang 默认目标 `aarch64-unknown-linux-android30`。
- 依赖（`-24` control 的 `Depends`，apt 会自动安装）：`libc++`、`ndk-sysroot`、`libcurl`、`libedit`、`libffi`、`libgit2`、`liblzma`、`libxml2`、`ncurses`、`ncurses-ui-libs`、`openssl`、`perl`、`python (>= 3.14)`、`python (<< 3.15)`、`spirv-tools`、`zlib`、`zstd`、`yasm`、`make`、`libprotobuf`、`libevent`、`shaderc (>= 2026.4-1)`、`vulkan-headers (>= 1.4.369)`、`vulkan-loader-android`、`cmake`、`ninja`、`lua54`、`tree-sitter`。
- 当前已完成：LLVM `native` / `tooling` / `expanded` / `extras` 共 10 组定向门、Rust↔LLVM 关系验证、四 ABI NDK 静态 Rust 验证，以及 Mali FP16/INT8/协作矩阵 6 规格 GPU/CPU 数值对拍。
- 已知缺口：`riscv64` 的 Rust `std` 未随包提供；上游 LLVM `check-llvm` 全量回归未运行，以上定向门不代表全量回归通过。
- 本包替换系统包，`pkg upgrade` 时官方 `clang`/`rust` 若被重新安装会与本包冲突（`Conflicts` 会拦下）。想长期保留自定义工具链，建议 `apt-mark manual llvm-rust-system` 并留意 `apt upgrade` 的输出。
- 未在其它 Android 版本/ROM 上验证，仅作者自用设备（MTK 平台，Android 17）实测。
- 二进制来自作者本机自举构建，不是 Termux 官方产物；**不要**拿本包的构建问题给 termux-packages 提 issue。

## 许可

`-24` 解包件中实际包含 `$PREFIX/share/doc/llvm-rust-system/copyright`（DEP-5）、Rust 的 MIT/Apache 许可文件及 mold 的 MIT 许可文件。主要组件许可概览：

| 组件 | 许可/随包说明 |
|---|---|
| LLVM / Clang / LLD / MLIR / compiler-rt | Apache-2.0 WITH LLVM-exception |
| Rust | MIT 或 Apache-2.0 |
| mold / `mold-wrapper.so` | MIT，Copyright (c) 2023 Rui Ueyama |
| Android NDK | NDK 发行包自带 `NOTICE`、`NOTICE.toolchain` 和组件级 license/notice 文件，位于 `$PREFIX/opt/android-ndk/` |

版本与源码 commit 以 `share/doc/llvm-rust-system/provenance.json` 为准。`-24` 的 `packaging/copyright` 组件来源摘要已同步到 LLVM 24 / Rust 1.102 / mold 3.0.0 / NDK r30 beta2。NDK 的组件级许可请按其随包 notice/license 文件核对。

本仓库的脚本与文档：见 `LICENSE`。

## 版本策略

每个 release 一个 tag，asset 里挂 `.deb` + `.sha256`。当前 `-24` 包为 1,410,845,530 B（约 1.31 GiB）；仓库只保留最近 2–3 个版本，旧 asset 单独删除（tag 保留）。

`.sha256` 必须是 **basename 形式**（`<hash>  <文件名>`）。构建阶段留下的那份常是
`sha256sum <绝对路径>` 的产物，直接上传会让下载者的 `sha256sum -c` 去找构建机路径而失败；
`tools/publish-release.sh` 现在会强制重建并在上传后复核远端 digest/大小。

**发布前验货**（在 Wi-Fi 上跑；默认全量下载，`--extract` 做全量 md5，`--smoke` 跑 clang/rustc/cargo/mold + TLS 探针）：

```bash
tools/verify-release.sh --deb ./llvm-rust-system_24.0.0git+rust1.102.0+mold3.0.0-24_aarch64.deb --extract --smoke
# 使用本地文件验货；--extract 解包核验，--smoke 运行 clang/rustc/cargo/mold + TLS 探针
tools/test-publish-chain.sh # 发布链路的回归测试
```

**非工具链的 release（例如官方回滚集）必须勾选 Pre-release**，否则它比版本 release
新，会抢走 GitHub 的 `releases/latest` 指针，`releases/latest/download/...` 链接就指错了。
（`install.sh` 按 asset 名 `llvm-rust-system_*_aarch64.deb` 过滤，并核对下载到的包
`Package` 字段，所以即使指针漂了也不会装错包。）
