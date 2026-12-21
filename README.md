# Image Compressor

A reusable GitHub Action that generates compressed WebP copies of Git-tracked images. Originals and existing WebP files stay unchanged.

## 使用

```yaml
- uses: actions/checkout@v4
- uses: Saber2pr/image-compressor@v1.0.0
  id: images
  with:
    quality: '82'
    max-dimension: '2048'
```

例如 `images/header.png` 会生成 `images/header.png.webp`，保留原扩展名以避免同名 PNG/JPG 互相覆盖。默认递归处理整个仓库；也可以通过 `path: images` 只处理指定目录。只读取 Git 已跟踪的图片，新增文件需先纳入 Git。

## 配置

| Input | 默认值 | 说明 |
| --- | --- | --- |
| `path` | `.` | 相对于 GitHub workspace 的目录，递归包含子目录，不能越出 workspace |
| `quality` | `82` | WebP 质量，1–100 |
| `max-dimension` | `2048` | 最长边上限，小图不放大；`0` 保留原尺寸 |
| `method` | `6` | 编码耗时级别，0–6，越高通常体积越小 |
| `manifest` | `.image-compressor-manifest.json` | 相对于 path 的 JSON 清单路径，需随输出一起保留 |
| `stage` | `false` | 是否仅将生成文件和清单暂存到 Git；不执行 commit 或 push |

支持 JPEG、PNG/APNG、GIF、BMP、TIFF、ICO、AVIF。GIF/APNG 保留动画帧、时长及循环；多页 TIFF 使用首帧。保留透明背景和色彩配置，修正 EXIF 方向后不携带 EXIF 元数据。SVG 等矢量图不栅格化，已有 WebP 不重复压缩。极大的动画会明确报错，避免耗尽内存。

清单记录源文件、参数和输出摘要：未变化时跳过编码；源文件或参数变化时重建；缺失或被修改的自动输出会修复。源文件被删除后，只删除仍与清单一致的自动输出，手工修改过的副本保留。遇到未管理的同名输出会报错，不会覆盖原文件。

压缩是有损的，具体节省比例随图片内容变化，个别极小图片可能变大。可以调高 quality 或将 max-dimension 设为 0。Action 使用独立临时 Python 环境安装固定版本 Pillow，处理结束后清理，不替换调用者安装的 Python 包。

## 输出

通过 `steps.images.outputs` 读取：`images`（源图数）、`converted`（本次编码数）、`source-bytes`、`output-bytes`、`saved-percent`、`changed`（true/false）。日志和步骤总结也会展示统计。所有统计针对支持的非 WebP 源图片。

## 自动提交示例

Action 本身不需要 GitHub Token，不自动提交、推送、部署或清除 CDN 缓存。以下流程由调用仓库决定是否写回：

```yaml
name: Compressed images
on:
  push:
    branches: [main]
  workflow_dispatch:
permissions:
  contents: write
concurrency:
  group: compressed-images-main
  cancel-in-progress: false
jobs:
  images:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          ref: main
      - uses: Saber2pr/image-compressor@v1.0.0
        with:
          stage: 'true'
      - name: Commit generated files
        run: |
          set -euo pipefail
          if git diff --cached --quiet; then exit 0; fi
          git config user.name 'github-actions[bot]'
          git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
          git commit -m 'chore: generate compressed WebP images'
          git push origin HEAD:main
```

不要在不可信 PR 中运行写回步骤；PR 可以只调用 Action 试转，保持 contents: read。非快进推送会失败，不覆盖并发上传的新图片，重跑时应 checkout 最新主分支。

如果使用 GitHub Pages 分支式发布，机器人 GITHUB_TOKEN 的提交不会自动触发 Pages 构建，调用者应在必要时请求 Pages Build API，或接入自己的 Pages 发布流程。完整接入示例见 [blog-assets](https://github.com/Saber2pr/blog-assets)。缓存失效也由调用仓库处理。

## 开发和测试

实现位于 `scripts/generate_webp.py`，Action 入口是 `action.yml` 和 `bootstrap.py`，固定依赖在 `requirements.txt`，测试位于 `tests/`。本地在仓库根目录运行：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/generate_webp.py --root . --quality 82 --max-dimension 2048
```

CI 运行单元测试，并通过 `uses: ./` 在实际 runner 中校验消费者调用、配置、暂存和 Action outputs。MIT License。
