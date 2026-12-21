# WSL 离线语音输入

当前只保留 ASR 接口，复用 WSL 的 `/opt/offline-ai` 模型：

```text
/opt/offline-ai/envs/asr/bin/python /mnt/d/dongmeng/voice/asr_service.py
```

服务地址：`127.0.0.1:8300`。浏览器麦克风录音后由 Agent `/api/agent/asr` 调用。
