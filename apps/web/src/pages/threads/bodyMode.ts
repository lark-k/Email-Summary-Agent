export type BodyMode = 'compare' | 'cleaned' | 'original';

export const BODY_MODES: readonly BodyMode[] = ['compare', 'cleaned', 'original'];

const STORAGE_KEY = 'ui.thread.bodyMode';

/** The body view chosen last on this browser; side by side the first time. */
export function storedBodyMode(): BodyMode {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    return BODY_MODES.includes(value as BodyMode) ? (value as BodyMode) : 'compare';
  } catch {
    return 'compare';
  }
}

export function storeBodyMode(mode: BodyMode): void {
  try {
    localStorage.setItem(STORAGE_KEY, mode);
  } catch {
    // Private mode: the choice lasts for this visit only.
  }
}
