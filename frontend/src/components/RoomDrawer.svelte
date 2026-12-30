<script lang="ts">
  import { FolderOpen, Globe, HelpCircle, Plus, RotateCcw, Trash2, X } from "@lucide/svelte";
  import { del, patch, post } from "../lib/api";
  import type { Dict } from "../lib/i18n";
  import type { DiscussionProfile, Room, Seat } from "../lib/types";

  let { room, agentsStatus, allModels, t, onClose, onRoomChanged, onToast }: Props = $props();
  let showProfileHelp = $state(false);
  const PROFILE_TIPS: Record<string, string> = $derived({
    economy: t.ui.economyOneMemberDraftsAnotherReviews,
    balance: t.ui.balancedRecommendedIndependentDraftsInRound,
    deep: t.ui.deep35RoundsOfDetailed,
  });

  interface Props {
    room: Room;
    agentsStatus: any;
    allModels: any[];
    t: Dict;
    onClose: () => void;
    onRoomChanged: (room: Room) => void;
    onToast: (msg: string) => void;
  }

  const CHARACTER_CHOICES = $derived([
    { id: "ywon", label: t.ui.youwonPurple, color: "#9a7be0" },
    { id: "ignis", label: t.ui.ignisFire, color: "#f0773f" },
    { id: "sunny", label: t.ui.sunnyGold, color: "#f2b632" },
    { id: "frost", label: t.ui.frostIce, color: "#35b3a6" },
    { id: "rose", label: t.ui.roseCoral, color: "#e86a9c" },
  ]);

  let budgetInput = $state(room.budget_limit_usd !== null ? String(room.budget_limit_usd) : "");
  let folderWarnings = $state<string[]>([]);

  $effect(() => {
    budgetInput = room.budget_limit_usd !== null ? String(room.budget_limit_usd) : "";
  });

  const providerOptions = $derived.by(() => {
    const cli = Object.values(agentsStatus?.cli || {}).map((c: any) => ({
      id: `cli_${c.id}`,
      label: `${c.name} CLI${c.cli_available ? "" : (" " + t.ui.notFoundLabel)}`,
    }));
    const mcp = Object.values(agentsStatus?.cli || {}).map((c: any) => ({
      id: `mcp_${c.id}`,
      label: `${c.name}${t.ui.appMCP}`,
    }));
    const apis = (agentsStatus?.connections?.connected || []).map((c: any) => ({
      id: c.id,
      label: `${c.name} (API)`,
    }));
    return [...cli, ...apis, ...mcp];
  });

  function modelsForSeat(seat: Seat): { value: string; label: string }[] {
    if (seat.transport === "http") {
      const list = allModels.filter((m) => m.provider_id === seat.provider_id);
      return list.map((m) => ({ value: m.id, label: `${m.free ? "🆓 " : ""}${m.name || m.id}` }));
    }
    return agentsStatus?.cli?.[seat.app]?.models || [{ value: "", label: t.ui.default }];
  }

  function effortsForSeat(seat: Seat): { value: string; label: string }[] {
    if (seat.transport === "http") {
      const m = allModels.find((x) => x.provider_id === seat.provider_id && x.id === seat.model);
      return [{ value: "", label: t.ui.default }, ...(m?.efforts || []).map((e: string) => ({ value: e, label: e }))];
    }
    return agentsStatus?.cli?.[seat.app]?.efforts || [{ value: "", label: t.ui.default }];
  }

  async function updateRoomField(body: Record<string, unknown>) {
    try {
      const res = await patch(`/api/rooms/${room.id}`, body);
      if (res.folder_warnings) folderWarnings = res.folder_warnings;
      onRoomChanged(res.room);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotUpdateRoom);
    }
  }

  async function updateSeat(seatId: string, body: Record<string, unknown>) {
    try {
      const res = await patch(`/api/rooms/${room.id}/seats/${seatId}`, body);
      onRoomChanged(res.room);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotUpdateMember);
    }
  }

  async function addSeat() {
    try {
      const res = await post(`/api/rooms/${room.id}/seats`, {});
      onRoomChanged(res.room);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotAddMember);
    }
  }

  async function removeSeat(seatId: string) {
    try {
      const res = await del(`/api/rooms/${room.id}/seats/${seatId}`);
      onRoomChanged(res.room);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotRemoveMember);
    }
  }

  async function pickFolder() {
    try {
      const res = await post("/api/project/pick-folder", { initial_dir: room.project_dir || "" });
      if (res.path) {
        await updateRoomField({ project_dir: res.path });
      }
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotOpenFolderPicker);
    }
  }

  async function saveBudget() {
    const trimmed = budgetInput.trim();
    if (!trimmed) {
      await updateRoomField({ clear_budget_limit: true });
      onToast(t.ui.budgetLimitRemoved);
      return;
    }
    const val = Number(trimmed);
    if (Number.isNaN(val) || val < 0) {
      onToast(t.ui.enterANumber0);
      return;
    }
    await updateRoomField({ budget_limit_usd: val });
    onToast(`${t.ui.budgetLimit}${val.toFixed(2)}`);
  }
</script>

<aside class="drawer" aria-label={t.tuneCouncil}>
  <header class="flex items-center justify-between px-4 py-3 border-b" style="border-color:var(--line)">
    <h2 style="font:var(--h2)">{t.tuneCouncil}</h2>
    <button type="button" class="ghost text-sm" onclick={onClose}>{t.close}</button>
  </header>

  <div class="flex-1 overflow-y-auto p-4 flex flex-col gap-4">
    <p class="text-xs" style="color:var(--soft)">{t.equalRule}</p>

    <!-- Seats -->
    <div class="flex flex-col gap-2">
      {#each room.seats as seat (seat.id)}
        <div class="p-3 rounded-2xl flex flex-col gap-2 border" style="background:var(--field);border-color:var(--line)">
          <div class="flex items-center gap-2">
            <span class="w-3 h-3 rounded-full shrink-0" style:background={seat.color || "var(--main)"}></span>
            <input
              class="font-semibold text-sm flex-1 min-w-0 bg-transparent border-b border-transparent focus:border-current px-1"
              value={seat.name}
              maxlength="18"
              onchange={(e) => updateSeat(seat.id, { name: (e.target as HTMLInputElement).value })}
            />
            {#if room.seats.length > 2}
              <button type="button" class="ghost text-xs px-1.5" onclick={() => removeSeat(seat.id)}>{t.remove}</button>
            {/if}
          </div>

          <div class="grid grid-cols-1 gap-1.5 text-xs">
            <div class="grid grid-cols-[1fr_auto] gap-1.5 items-center">
              <select
                class="px-2 py-1.5 rounded-lg border min-w-0"
                style="background:var(--card);border-color:var(--line)"
                title={t.ui.appearanceInThe3DHall}
                value={seat.avatar_id || "ywon"}
                onchange={(e) => {
                  const id = (e.target as HTMLSelectElement).value;
                  const ch = CHARACTER_CHOICES.find((c) => c.id === id);
                  updateSeat(seat.id, { avatar_id: id, color: ch?.color || seat.color });
                }}
              >
                {#each CHARACTER_CHOICES as ch}
                  <option value={ch.id}>{t.ui.character} {ch.label}</option>
                {/each}
              </select>
              <input
                type="color"
                class="w-7 h-7 rounded-lg cursor-pointer border p-0.5"
                style="background:var(--card);border-color:var(--line)"
                title={t.ui.memberColor}
                value={seat.color || "#9a7be0"}
                onchange={(e) => updateSeat(seat.id, { color: (e.target as HTMLInputElement).value })}
              />
            </div>

            <select
              class="px-2 py-1.5 rounded-lg border"
              style="background:var(--card);border-color:var(--line)"
              value={seat.provider_id}
              onchange={(e) => updateSeat(seat.id, { provider_id: (e.target as HTMLSelectElement).value })}
            >
              {#each providerOptions as opt}
                <option value={opt.id}>{opt.label}</option>
              {/each}
            </select>

            <div class="grid grid-cols-2 gap-1.5">
              <select
                class="px-2 py-1.5 rounded-lg border min-w-0"
                style="background:var(--card);border-color:var(--line)"
                value={seat.model}
                onchange={(e) => updateSeat(seat.id, { model: (e.target as HTMLSelectElement).value })}
              >
                {#each modelsForSeat(seat) as m}
                  <option value={m.value}>{m.label}</option>
                {/each}
              </select>

              <select
                class="px-2 py-1.5 rounded-lg border min-w-0"
                style="background:var(--card);border-color:var(--line)"
                value={seat.effort}
                onchange={(e) => updateSeat(seat.id, { effort: (e.target as HTMLSelectElement).value })}
              >
                {#each effortsForSeat(seat) as ef}
                  <option value={ef.value}>{ef.label}</option>
                {/each}
              </select>
            </div>

            <div class="flex items-center justify-between gap-2 pt-1">
              <label class="flex items-center gap-1.5 cursor-pointer" style="color:var(--soft)">
                <input
                  type="checkbox"
                  checked={seat.is_executor}
                  disabled={seat.transport === "mcp"}
                  onchange={(e) => updateSeat(seat.id, { is_executor: (e.target as HTMLInputElement).checked })}
                />
                <span>{t.executorLabel}</span>
              </label>
              <button
                type="button"
                class="ghost text-xs px-1.5 py-0.5"
                onclick={() => post(`/api/rooms/${room.id}/seats/${seat.id}/reset-session`).then((r) => { onRoomChanged(r.room); onToast(t.ui.sessionReset); })}
              >
                {t.ui.resetSession}
              </button>
            </div>

            {#if seat.paused_reason}
              <div class="flex items-center justify-between text-xs p-1.5 rounded-lg" style="background:color-mix(in srgb, var(--risk) 12%, var(--card));color:var(--risk-text)">
                <span class="truncate">{t.ui.paused} {seat.paused_reason}</span>
                <button
                  type="button"
                  class="underline shrink-0"
                  onclick={() => post(`/api/rooms/${room.id}/seats/${seat.id}/resume`).then((r) => onRoomChanged(r.room))}
                >
                  {t.ui.restore}
                </button>
              </div>
            {/if}
          </div>
        </div>
      {/each}

      {#if room.same_model_groups?.length}
        <p class="text-xs" style="color:var(--risk-text)">⚠ {t.sameModelWarn}</p>
      {/if}

      <button type="button" class="btn-sec text-sm w-full" disabled={room.seats.length >= 5} onclick={addSeat}>
        {room.seats.length >= 5 ? t.ui.fiveMembersMaximum : `+ ${t.addMember}`}
      </button>
    </div>

    <!-- Discussion Profile & Mode -->
    <div class="grid gap-2.5 pt-2 border-t text-xs" style="border-color:var(--line)">
      <div class="flex items-center gap-1.5">
        <span class="font-semibold text-sm">{t.profile}</span>
        <button
          type="button"
          class="ghost p-0.5 rounded-full"
          title={t.ui.discussionProfiles}
          onclick={() => (showProfileHelp = !showProfileHelp)}
        >
          <HelpCircle size={15} />
        </button>
      </div>
      {#if showProfileHelp}
        <div class="p-2.5 rounded-xl border flex flex-col gap-1 text-xs" style="background:var(--card);border-color:var(--line);color:var(--soft)">
          <div><strong style="color:var(--ink)">{t.ui.economy}</strong> {t.ui.oneDraftAndOneReviewOthers}</div>
          <div><strong style="color:var(--ink)">{t.ui.balanced}</strong> {t.ui.independentDraftsReviewOfSummariesThen}</div>
          <div><strong style="color:var(--ink)">{t.ui.deep}</strong> {t.ui.multipleRoundsOfDebateForCritical}</div>
        </div>
      {/if}
      <div class="grid grid-cols-3 gap-1.5">
        {#each [["economy", t.profileEconomy], ["balance", t.profileBalance], ["deep", t.profileDeep]] as [val, label]}
          <button
            type="button"
            class="py-1.5 px-2 rounded-xl border text-center"
            title={PROFILE_TIPS[val]}
            style:background={room.discussion_profile === val ? "var(--main)" : "var(--field)"}
            style:color={room.discussion_profile === val ? "var(--on-main)" : "var(--ink)"}
            style="border-color:var(--line)"
            onclick={() => updateRoomField({ discussion_profile: val as DiscussionProfile })}
          >
            {label}
          </button>
        {/each}
      </div>

      <!-- Folder & 2-level access -->
      <div class="font-semibold text-sm pt-1 flex items-center gap-1.5"><FolderOpen size={15} /> {t.ui.projectFolderAndAccess}</div>
      <div class="flex items-center gap-1.5">
        <input
          class="flex-1 min-w-0 px-2.5 py-1.5 rounded-xl border text-xs"
          style="background:var(--field);border-color:var(--line)"
          value={room.project_dir}
          placeholder={t.folderNone}
          onchange={(e) => updateRoomField({ project_dir: (e.target as HTMLInputElement).value })}
        />
        <button type="button" class="btn-sec text-xs" onclick={pickFolder}>{t.ui.choose}</button>
      </div>
      <div class="grid grid-cols-2 gap-1.5">
        <button
          type="button"
          class="py-1.5 px-2 rounded-xl border"
          style:background={room.access_mode === "readonly" ? "var(--active)" : "var(--field)"}
          style="border-color:var(--line)"
          onclick={() => updateRoomField({ access_mode: "readonly" })}
        >
          {t.ui.level1} {t.readonly}
        </button>
        <button
          type="button"
          class="py-1.5 px-2 rounded-xl border"
          style:background={room.access_mode === "full" ? "color-mix(in srgb, var(--main) 22%, var(--field))" : "var(--field)"}
          style="border-color:var(--line)"
          onclick={() => updateRoomField({ access_mode: "full" })}
        >
          {t.ui.level2} {t.fullAccess}
        </button>
      </div>
      {#each folderWarnings as w}
        <p class="text-xs" style="color:var(--risk-text)">⚠ {w}</p>
      {/each}

      <!-- Room budget -->
      <div class="font-semibold text-sm pt-1">{t.budgetLabel}</div>
      <div class="flex items-center gap-1.5">
        <input
          type="number"
          step="0.05"
          min="0"
          class="flex-1 min-w-0 px-2.5 py-1.5 rounded-xl border text-xs"
          style="background:var(--field);border-color:var(--line)"
          bind:value={budgetInput}
          placeholder={t.ui.unlimited}
        />
        <button type="button" class="btn-sec text-xs" onclick={saveBudget}>{t.ui.set}</button>
      </div>
      <div style="color:var(--soft)">{t.ui.apiSpend}{(room.budget_spent_usd || 0).toFixed(4)}</div>

      <!-- Input mode & Web search -->
      <div class="flex items-center justify-between pt-1">
        <span class="flex items-center gap-1.5"><Globe size={14} /> {t.ui.webSearch}</span>
        <input
          type="checkbox"
          checked={room.web_search_enabled}
          onchange={(e) => updateRoomField({ web_search_enabled: (e.target as HTMLInputElement).checked })}
        />
      </div>
      <div class="flex items-center justify-between">
        <span>{t.ui.inputMode}</span>
        <select
          class="px-2 py-1 rounded-lg border"
          style="background:var(--field);border-color:var(--line)"
          value={room.input_mode}
          onchange={(e) => updateRoomField({ input_mode: (e.target as HTMLSelectElement).value })}
        >
          <option value="council">{t.ui.councilBuffer}</option>
          <option value="live">{t.ui.liveChat}</option>
        </select>
      </div>
    </div>
  </div>
</aside>
