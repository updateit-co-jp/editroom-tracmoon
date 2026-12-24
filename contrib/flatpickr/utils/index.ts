export const pad = (number: string | number, length = 2) =>
  `000${number}`.slice(length * -1);
export const int = (bool: boolean) => (bool === true ? 1 : 0);

/* istanbul ignore next */
export function debounce<F extends Function>(fn: F, wait: number) {
  let t: NodeJS.Timeout;
  return function (this: any) {
    const args = arguments;
    clearTimeout(t);
    t = setTimeout(() => fn.apply(this, args), wait);
  };
}

/**
 * Dates hold wall-clock time in their UTC fields, so the browser's daylight
 * saving time never shifts them. Return the browser's current wall time.
 */
export function wallClockNow() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000);
}

export const arrayify = <T>(obj: T | T[]): T[] =>
  obj instanceof Array ? obj : [obj];

export type IncrementEvent = MouseEvent & { delta: number; type: "increment" };
