import { lazy, type ComponentType } from "react";

const RELOADED = "wms-chunk-reload";

/** React.lazy for a named page export. If the file is gone because a new version was deployed
 *  while this tab was open, reload once to pick up the new version instead of showing an error. */
export function lazyPage<K extends string>(load: () => Promise<Record<K, ComponentType>>, name: K) {
  return lazy(async () => {
    try {
      const mod = await load();
      sessionStorage.removeItem(RELOADED);
      return { default: mod[name] };
    } catch (err) {
      if (!sessionStorage.getItem(RELOADED)) {
        sessionStorage.setItem(RELOADED, "1");
        window.location.reload();
        return new Promise<never>(() => {});
      }
      throw err;
    }
  });
}
