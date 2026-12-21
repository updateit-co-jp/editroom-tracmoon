export {};

declare global {
  interface Window {
    flatpickr: typeof import("../index").default;
  }
}
