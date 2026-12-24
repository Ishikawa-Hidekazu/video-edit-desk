# Video Edit Desk control guide

[English guide](README.md) · [日本語ガイド](README.ja.md)

Use the Japanese label column to match each action to the Japanese interface. Some labels identify a field or a status message.

## Try the demo

| Action | Japanese label | Where to look |
| --- | --- | --- |
| Review pending captions | 確認待ち字幕 | Sidebar below the clips |
| Approve a caption | 承認 | Next to a pending caption |
| Edit caption text | 字幕本文 | Text field in the caption panel |
| Save | 保存 | Top right |
| Check the saved revision | 版 2 | Top bar after the first demo edit |
| Choose output size | 出力解像度 | Above the video |
| Preview the full edit | 通し再生 | Beside the resolution menu |
| Jump to a cut | カットから再生 | Preview window |
| Close the preview | 閉じる | Preview window |
| Export an MP4 | MP4出力 | Beside the preview button |
| Check that the file was saved | 保存済み | Export result above the video |

## Edit your own clips

| Action | Japanese label |
| --- | --- |
| Add a range | 範囲を追加 |
| Set the start or end | 開始を設定 / 終了を設定 |
| Mute | 消音 |
| Add a caption | 字幕を追加 |
| Move earlier or later | 前へ / 後へ |
| Exclude or include again | 除外 / 使用に戻す |
| Cancel rendering | 生成を中止 |
| Confirm rendering has stopped | 停止完了 |

## Undo and restore

| Action | Japanese label |
| --- | --- |
| Undo an unsaved edit | 元に戻す |
| Open the revision history | 履歴 / 保存履歴 |
| Select the first revision | 版 1 |
| Restore and confirm | 復元 / 復元する |

## Caption data

The project file uses `"kind":"字"` to identify a text caption. Keep this value unchanged when editing JSON, regardless of the language of the caption itself.
