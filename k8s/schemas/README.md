# k8s schema（vendored）

这里是 k8s 清单校验用的 JSON schema，**vendored 在库里**而不是运行时下载。

## 为什么 vendored

`kubeconform` 默认从 GitHub CDN 下载 schema。那条连接经常卡在 `SYN_SENT` ——
表现为校验步骤无限期挂住，整个 CI job 跟着挂死。门禁自己变成负担，这比没有
门禁更糟：看板上是一盏绿灯，实际什么都没检查。

schema 全部加起来 1.4MB，入库成本可以忽略，换来的是校验完全不依赖网络。

## 来源

来自 [yannh/kubernetes-json-schema](https://github.com/yannh/kubernetes-json-schema)，
`v1.31.0-standalone-strict`（严格模式：不允许 schema 之外的额外字段）。

文件按 **kind 小写**命名，因为 kubeconform 的模板变量 `{{ .ResourceKind }}`
拿到的是小写 kind：

| kind | 文件 |
| --- | --- |
| ConfigMap | `configmap.json` |
| Deployment | `deployment.json` |
| Job | `job.json` |
| NetworkPolicy | `networkpolicy.json` |
| Service | `service.json` |

## 升级 schema 版本

1. 改 `tests/script/validate_k8s_manifests.py` 里的 `_K8S_VERSION`；
2. 重新下载对应版本的 schema 并按 kind 小写命名放进 `1.<版本>/`：

   ```bash
   version=1.31.0
   base="https://raw.githubusercontent.com/yannh/kubernetes-json-schema/master/v${version}-standalone-strict"
   mkdir -p "k8s/schemas/${version}"
   curl -sfL -o "k8s/schemas/${version}/configmap.json"      "${base}/configmap-v1.json"
   curl -sfL -o "k8s/schemas/${version}/deployment.json"     "${base}/deployment-apps-v1.json"
   curl -sfL -o "k8s/schemas/${version}/job.json"            "${base}/job-batch-v1.json"
   curl -sfL -o "k8s/schemas/${version}/networkpolicy.json"  "${base}/networkpolicy-networking-v1.json"
   curl -sfL -o "k8s/schemas/${version}/service.json"        "${base}/service-v1.json"
   ```

3. 清单里出现新的 kind 时，补上它的 schema —— 少一个 kind，kubeconform 就会
   退回网络下载，那条卡死的路就又回来了。

校验：

```bash
make k8s-validate
```
