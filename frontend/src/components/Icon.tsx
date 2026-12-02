const paths = {
  trash: "M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m4 4v5m4-5v5",
  attachment: "m7 13 7-7a3 3 0 0 1 4 4l-9 9a5 5 0 0 1-7-7l9-9m-4 10-1 1a1.4 1.4 0 0 0 2 2l8-8",
  home: "M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1zM9 21v-7h6v7",
  history: "M4 5v5h5M4.6 9a8 8 0 1 1-.2 6M12 8v4l3 2",
  transfer: "M3 7h17m-4-4 4 4-4 4m5 6H4m4-4-4 4 4 4",
  sparkle: "M12 2c1 6 3 8 8 10-5 1-7 4-8 9-2-5-4-8-9-9 5-2 7-4 9-10ZM19 2v5m-2.5-2.5h5",
  wallet: "M20 8V5H5a2 2 0 0 0 0 4h16v11H5a2 2 0 0 1-2-2V7m18 6h-5a2 2 0 1 0 0 4h5",
  eye: "M2 12s4-6 10-6 10 6 10 6-4 6-10 6S2 12 2 12Zm13 0a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
  eyeOff: "m3 3 18 18M10 6.2c.7-.1 1.3-.2 2-.2 6 0 10 6 10 6s-1 1.6-3 3M6 7.5C3.5 9.3 2 12 2 12s4 6 10 6c1.6 0 3.1-.4 4.4-1M9 12a3 3 0 0 0 3 3",
  chevron: "m9 6 6 6-6 6",
  upRight: "M6 18 18 6M7 6h11v11",
  downLeft: "M18 6 6 18m0-11v11h11",
  building: "M3 21h18M6 21V8l6-4 6 4v13M9 11h.01M15 11h.01M9 15h.01M15 15h.01M12 21v-3",
  microphone: "M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0zm-3 6v1a6 6 0 0 0 12 0v-1m-6 7v4m-3 0h6",
  send: "M12 20V4m-6 6 6-6 6 6",
  settings: "M4 7h16M4 17h16M8 4v6m8 4v6",
  close: "m6 6 12 12M18 6 6 18",
  back: "M19 12H5m6-6-6 6 6 6",
  logout: "M15 4h4a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-4M10 8l-4 4 4 4m-4-4h11",
  system: "M4 5h16v12H4zM8 21h8m-4-4v4",
  sun: "M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5m-2 7a5 5 0 1 1-10 0 5 5 0 0 1 10 0Z",
  moon: "M20.9 14.5A9 9 0 0 1 9.5 3.1 9 9 0 1 0 20.9 14.5Z",
  volume: "M11 5 6 9H3v6h3l5 4zm4 4a4 4 0 0 1 0 6m3-9a8 8 0 0 1 0 12",
  repeat: "m17 2 4 4-4 4M3 11V9a4 4 0 0 1 4-4h14M7 22l-4-4 4-4m14-3v2a4 4 0 0 1-4 4H3",
  stop: "M8 8h8v8H8z",
  bell: "M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4",
  shield: "M12 3 5 6v5c0 4.6 2.9 7.9 7 9 4.1-1.1 7-4.4 7-9V6zM9 12l2 2 4-4",
  document: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
  help: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Zm-2.2-10.5a2.2 2.2 0 1 1 3.4 1.9c-.7.4-1.2.9-1.2 1.9m0 3h.01",
  info: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Zm0-9v5m0-8h.01",
} as const;

export type IconName = keyof typeof paths;

export function Icon({ name }: { name: IconName }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={paths[name]} />
    </svg>
  );
}
