---
name: files
title: 文件查找与阅读
description: 查找电脑上的文件，读取本机文本、PDF、Word、PPT 和文件属性。
prompt: 列出这个文件夹的内容，告诉我有哪些文档。
---
工作区用相对路径，工作区外用完整本地路径。可直接用桌面、下载、文档等常用目录名。
查磁盘和常用目录用 list_locations，列目录用 list_files，按文件名用 find_files，搜文件正文用 search_text，读取文档用 read_text。不要把本机信息交给网页工具。
只查看与任务有关的文件。截断时说明范围，找不到时区分路径错误、权限受限和搜索未完成。按真实文件名和页码引用。
