.PHONY: docs serve

# GitHub Pages 站点（mkdocs-material）。源文件在 webdocs/，输出 _site/。
docs:
	python3 -m mkdocs build

serve:
	python3 -m mkdocs serve
