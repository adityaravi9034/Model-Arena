const DOMAIN_COLORS: Record<string, string> = {
  tabular: "bg-blue-100 text-blue-700",
  nlp: "bg-purple-100 text-purple-700",
  vision: "bg-amber-100 text-amber-700",
  timeseries: "bg-emerald-100 text-emerald-700",
  other: "bg-zinc-100 text-zinc-600",
};

export default function DomainBadge({ domain }: { domain: string }) {
  const color = DOMAIN_COLORS[domain] || DOMAIN_COLORS.other;
  return (
    <span
      className={`inline-block rounded-full px-2.5 py-0.5 text-xs font-medium ${color}`}
    >
      {domain}
    </span>
  );
}
