/**
 * True inside the Android app's WebView, which names itself in the user agent.
 * The app has its own menu, so the web UI's navigation is left out there.
 */
export const inMobileApp = () =>
  typeof navigator !== "undefined" && /\bGuaardvarkMobile\//.test(navigator.userAgent);

/** True in the Windows app's own window, whose menu sets how much memory WSL may use. */
export const inDesktopApp = () =>
  typeof navigator !== "undefined" && /\bElectron\//.test(navigator.userAgent);
