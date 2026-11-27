/** 撤销重做：快照栈，最多 60 步。 */
export interface CanvasSnapshot {
  nodes: unknown[];
  edges: unknown[];
}

export class History {
  private past: CanvasSnapshot[] = [];
  private future: CanvasSnapshot[] = [];
  private limit: number;

  constructor(limit = 60) { this.limit = limit; }

  /** 记录「操作前」的快照。 */
  push(snapshot: CanvasSnapshot): void {
    this.past.push(structuredClone(snapshot));
    if (this.past.length > this.limit) this.past.shift();
    this.future = [];
  }

  /** 撤销：传入当前快照，返回要恢复的快照（无历史则返回 null）。 */
  undo(current: CanvasSnapshot): CanvasSnapshot | null {
    const prev = this.past.pop();
    if (!prev) return null;
    this.future.push(structuredClone(current));
    return structuredClone(prev);
  }

  redo(current: CanvasSnapshot): CanvasSnapshot | null {
    const next = this.future.pop();
    if (!next) return null;
    this.past.push(structuredClone(current));
    return structuredClone(next);
  }

  get canUndo(): boolean { return this.past.length > 0; }
  get canRedo(): boolean { return this.future.length > 0; }
  get depth(): number { return this.past.length; }

  clear(): void { this.past = []; this.future = []; }
}
