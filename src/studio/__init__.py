# -*- coding: utf-8 -*-
"""Studio（语音合成编辑器）：独立项目、句级参数、MiMo 云端合成与导出。

分层：
- ``params``   句级参数模型/归一化/请求文本构造/缓存指纹
- ``splitter`` 确定性切句（对白/旁白）
- ``labeler``  LLM 分角色/情绪标注（人工与锁定保护，M2）
- ``store``    SQLite 读写（schema 13 的 studio_* 表）
- ``tts_client`` MiMo TTS 请求构造与调用（非流式 WAV）
- ``samples``  角色试音/上传/选样固化样本（M2）
- ``pitch_shift`` ffmpeg rubberband 半音偏移与 atempo/音量后处理
- ``renderer`` 单句渲染（缓存/takes/状态机）
- ``exporter`` 拼接/编码/时间轴/SRT
- ``service``  业务编排（项目/角色/行/任务/导出/标注/样本/缓存）
"""
