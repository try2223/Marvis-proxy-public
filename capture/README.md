# capture/ —— 抓包投放位

这个目录**故意保持为空**，它不是垃圾，是一个"落地点"。

## 谁在用

- `tools/parse_capture.py`：`os.path.isdir(path)` 时扫描本目录下的 `.har` / `.saz` / `.json`

## 怎么用

1. 用 mitmproxy / Fiddler / Charles 抓包，导出 `.har` 或 `.saz`
2. 丢进本目录
3. `py -3 tools\parse_capture.py capture`

## 注意

抓包文件常含 access_token / uskey，**别提交、别外传**。清理时直接删本目录里的文件，
但**不要删掉目录本身**——代码按路径读，目录不在会报错。
