/** In-console help drawer state; `hosts` counts mounted drawers so HelpLink knows whether one can open. */

import { createStore } from "zustand/vanilla";

import type { HelpTopic } from "./topics";

interface HelpDrawerState {
  hosts: number;
  topic: HelpTopic | null;
  anchor: string | undefined;
  open: (topic: HelpTopic, anchor?: string) => void;
  close: () => void;
  register: () => () => void;
}

export const helpDrawerStore = createStore<HelpDrawerState>()((set) => ({
  hosts: 0,
  topic: null,
  anchor: undefined,
  open: (topic, anchor) => set({ topic, anchor }),
  close: () => set({ topic: null, anchor: undefined }),
  register: () => {
    set((s) => ({ hosts: s.hosts + 1 }));
    return () => set((s) => ({ hosts: s.hosts - 1, topic: s.hosts === 1 ? null : s.topic }));
  },
}));
