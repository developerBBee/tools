# placeholder-asset

Android 用の仮素材（マージン付き・丸角四角の枠線画像）を対話式で生成するツール。
Python 3 標準ライブラリのみで動作（Pillow 不要）。

## 使い方

素材を出力したいディレクトリで実行する（その中の `placeholder_output/` に出力される）。

```sh
python3 path/to/tools/placeholder-asset/placeholder_asset.py
```

対話で以下を入力（`[ ]` 内は既定値。Enter でそのまま採用）。

| 項目 | 内容 |
|---|---|
| 名前 | Android リソース名（`[a-z][a-z0-9_]*`） |
| 種類 | `png` / `svg`（既定: `png`） |
| 幅 / 高さ | PNG: hdpi px / SVG: dp |
| マージン | PNG: hdpi px / SVG: dp（既定: 短辺の 5%） |
| 角丸の半径 | PNG: hdpi px / SVG: dp（既定: 短辺の 10%） |
| 線幅 | PNG: hdpi px（既定: 3 = 2dp 相当） / SVG: dp（既定: 2） |
| 線の色 | `#RRGGBB` / `#AARRGGBB`（既定: `#888888`） |
| サイズ表示 | 枠内中央に「幅x高さ」（入力した値）を描画するか（既定: Yes） |

PNG の入力値は hdpi（1.5x）基準。内部で ÷1.5 して dp に換算し、各密度の倍率で出力する。

## 出力

実行ディレクトリに `placeholder_output/<名前>/` を作成（既存ならそのまま使う）。既存ファイルは上書き確認あり。

- SVG: `placeholder_output/<名前>/<名前>.svg`（width/height は dp 値）
- PNG: `placeholder_output/<名前>/drawable-{mdpi,hdpi,xhdpi,xxhdpi,xxxhdpi}/<名前>.png`
  - mdpi=1x, hdpi=1.5x, xhdpi=2x, xxhdpi=3x, xxxhdpi=4x（dp に対する倍率）
  - 入力した hdpi px × (各倍率 / 1.5) で、端数は四捨五入する。
    例: hdpi 150x100 → mdpi 100x67 / hdpi 150x100 / xhdpi 200x133 / xxhdpi 300x200 / xxxhdpi 400x267
  - 丸めが発生した密度は、出力ログに「※端数を四捨五入 (計算値 …px)」と表示する。

## 注意

- 線は素材の内側に収まるよう、マージン + 線幅/2 の位置に描画する。
- SVG のサイズ表示は `<text>` 要素のため、Android Studio の Vector Asset で
  VectorDrawable に変換すると文字は消える（枠線は残る）。
- PNG のサイズ表示は内蔵の 5x7 ビットマップフォントで描画する。素材が小さすぎて
  収まらない場合は文字を省略する。
