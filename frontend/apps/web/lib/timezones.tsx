/** US business time zones offered at signup and in settings. */
export const US_TIMEZONES: { id: string; label: string }[] = [
  { id: "America/New_York", label: "Eastern" },
  { id: "America/Chicago", label: "Central" },
  { id: "America/Denver", label: "Mountain" },
  { id: "America/Phoenix", label: "Arizona" },
  { id: "America/Los_Angeles", label: "Pacific" },
  { id: "America/Anchorage", label: "Alaska" },
  { id: "Pacific/Honolulu", label: "Hawaii" },
];

/** The browser's zone if it is one of ours (a US owner), else Central. */
export function defaultTimezone(): string {
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return US_TIMEZONES.some((z) => z.id === tz) ? tz : "America/Chicago";
}

export function TimezoneOptions({ current }: { current?: string }) {
  const known = US_TIMEZONES.some((z) => z.id === current);
  return (
    <>
      {current && !known && <option value={current}>{current}</option>}
      {US_TIMEZONES.map((z) => (
        <option key={z.id} value={z.id}>
          {z.label} ({z.id})
        </option>
      ))}
    </>
  );
}
