/** 离线示例标识：明确「本地示意素材、非模型生成结果」。 */
export function ExampleBadge({ compact = false }: { compact?: boolean }) {
  if (compact) {
    return <span className="tag example">本地示意 · 非模型生成</span>;
  }
  return (
    <div className="callout" style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
      <span style={{ fontSize: 14 }}>ⓘ</span>
      <span>
        当前为<strong>离线示例画布</strong>：使用本地示意素材回放整条管线，
        用于验证节点编排与配置灵活度，<strong>不是模型生成结果</strong>。
        真实出片链路在二期接入。
      </span>
    </div>
  );
}
