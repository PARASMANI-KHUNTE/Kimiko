export interface FeatureNavItem {
  id: string;
  href: string;
  icon: string;
  label: string;
  showInMobileBar: boolean;
  enabled?: boolean;
}

/**
 * Single declarative feature/navigation registry for the Kimiko dashboard.
 * Adding, reordering, or hiding a route only requires editing this list.
 */
export const FEATURE_REGISTRY: readonly FeatureNavItem[] = [
  { id: "chat", href: "/", icon: "💬", label: "Chat", showInMobileBar: true, enabled: true },
  { id: "agent", href: "/agent", icon: "🤖", label: "Agent", showInMobileBar: true, enabled: true },
  { id: "memory", href: "/memory", icon: "🧠", label: "Memory", showInMobileBar: true, enabled: true },
  { id: "plugins", href: "/plugins", icon: "🔌", label: "Plugins", showInMobileBar: false, enabled: true },
  { id: "mcp", href: "/mcp", icon: "🧰", label: "MCP Servers", showInMobileBar: false, enabled: true },
  { id: "providers", href: "/providers", icon: "⚡", label: "Providers", showInMobileBar: true, enabled: true },
  { id: "metrics", href: "/metrics", icon: "📊", label: "Metrics", showInMobileBar: true, enabled: true },
];

export function getEnabledFeatures(): FeatureNavItem[] {
  return FEATURE_REGISTRY.filter((item) => item.enabled !== false);
}

export function getMobileFeatures(): FeatureNavItem[] {
  return getEnabledFeatures().filter((item) => item.showInMobileBar);
}
