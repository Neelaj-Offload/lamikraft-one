"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { Route } from "next";
import { useState } from "react";
import { ProblemError } from "@/lib/api/errors";
import { MARKETPLACE_INVALIDATE, updateChannel, useChannels, type Channel } from "~/data/marketplaces";
import { ModeBadge } from "~/screens/sales/marketplaces/channels";
import { PageSection } from "~/shell/page";
import { QueryView } from "~/shell/states";
import { Badge, Banner, Button, DateText, EmptyState, GlassPanel, Skeleton, TextLink, toast } from "~/ui";
import { keyStatus, liveSwitch, type LiveSwitch } from "./marketplace-live";

export const MARKETPLACE_READ = "marketplaces.channel.read";

const problem = (error: unknown) => (error instanceof ProblemError ? (error.detail ?? error.title) : "The connection dropped. Try again.");

function KeyStatusText({ channel }: { channel: Pick<Channel, "kind" | "live_available"> }) {
  const status = keyStatus(channel);
  if (status.tone === "none") return <span className="t-body-sm text-ink-3">{status.label}</span>;
  return status.tone === "ready" ? (
    <Badge tone="leaf" icon="key" size="sm">
      {status.label}
    </Badge>
  ) : (
    <Badge icon="clock" size="sm">
      {status.label}
    </Badge>
  );
}

/** One channel: what it is, how it runs, whether its keys are set and, for managers, the Live switch. Presentational. */
export function MarketplaceRowView({
  channel,
  action,
  onSwitch,
  pending = false,
  error = null,
}: {
  channel: Channel;
  action: LiveSwitch | null;
  onSwitch?: (mode: LiveSwitch["mode"]) => void;
  pending?: boolean;
  error?: string | null;
}) {
  return (
    <li className="flex flex-col gap-3 px-5 py-4">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <div className="flex min-w-0 flex-col gap-1">
          <TextLink href={`/sales/marketplaces/${channel.id}` as Route} className="t-label text-ink">
            {channel.name}
          </TextLink>
          <p className="t-caption text-ink-3">
            {channel.listing_count} {channel.listing_count === 1 ? "product mapped" : "products mapped"} ·{" "}
            {channel.last_synced_at ? (
              <>
                last synced <DateText value={channel.last_synced_at} style="relative" />
              </>
            ) : (
              "not synced yet"
            )}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <ModeBadge channel={channel} />
          <KeyStatusText channel={channel} />
          {action ? (
            <Button variant="secondary" size="sm" loading={pending} onPress={() => onSwitch?.(action.mode)}>
              {action.label}
            </Button>
          ) : null}
        </div>
      </div>
      {error ? (
        <Banner tone="ember" title={`${channel.name} was not changed.`}>
          {error}
        </Banner>
      ) : null}
    </li>
  );
}

/** Calls the same PATCH the channel page uses; the server refuses Live without keys, and its reason is shown on the row. */
function MarketplaceRow({ channel }: { channel: Channel }) {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const toggle = useMutation({
    mutationFn: (mode: LiveSwitch["mode"]) => updateChannel(channel.id, { expected_version: channel.version, mode }),
    onMutate: () => setError(null),
    onSuccess: async (updated) => {
      await Promise.all(MARKETPLACE_INVALIDATE.map((queryKey) => queryClient.invalidateQueries({ queryKey })));
      toast.success(updated.mode === "live" ? `${channel.name} is Live` : `${channel.name} is back in Demo`);
    },
    onError: (e) => setError(problem(e)),
  });
  return <MarketplaceRowView channel={channel} action={liveSwitch(channel)} onSwitch={(mode) => toggle.mutate(mode)} pending={toggle.isPending} error={error} />;
}

/** With `marketplaces.channel.read`: each sales channel's mode and keys; managers turn Live on or off here. */
export function MarketplacesSection({ index }: { index?: number }) {
  const query = useChannels();
  return (
    <PageSection
      title="Marketplaces"
      description="Live sends stock to the platform and takes its real orders. API keys are set on the server, never on this screen."
      index={index}
    >
      <QueryView
        query={query}
        what="Marketplaces"
        loading={
          <GlassPanel padding="md" className="flex flex-col gap-4" role="status" aria-label="Loading marketplaces">
            <Skeleton width="50%" height={18} />
            <Skeleton width="35%" />
          </GlassPanel>
        }
        isEmpty={(data) => data.length === 0}
        empty={
          <GlassPanel padding="lg">
            <EmptyState icon="globe" title="No marketplace channels yet" text="Amazon, Flipkart, Pepperfry and Website appear in Demo mode once the company has an active warehouse." />
          </GlassPanel>
        }
      >
        {(data) => (
          <GlassPanel padding="none" className="overflow-hidden">
            <ul className="m-0 list-none divide-y divide-line p-0" aria-label="Marketplace channels">
              {data.map((channel) => (
                <MarketplaceRow key={channel.id} channel={channel} />
              ))}
            </ul>
          </GlassPanel>
        )}
      </QueryView>
    </PageSection>
  );
}
