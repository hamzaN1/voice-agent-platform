export const INDUSTRIES = [
  { value: "dental", label: "Dental clinic" },
  { value: "medical", label: "Medical practice" },
  { value: "salon", label: "Salon & spa" },
  { value: "restaurant", label: "Restaurant" },
  { value: "home_services", label: "Home services" },
  { value: "legal", label: "Legal" },
  { value: "real_estate", label: "Real estate" },
  { value: "automotive", label: "Automotive" },
  { value: "other", label: "Other" },
] as const;

export function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export function allTimezones(): string[] {
  try {
    return Intl.supportedValuesOf("timeZone");
  } catch {
    return ["UTC"];
  }
}
