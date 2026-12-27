<script lang="ts">
	import {
		BarChart3,
		Bot,
		Calendar,
		Check,
		ChevronDown,
		ChevronUp,
		Clock,
		Copy,
		DollarSign,
		Filter,
		Flame,
		GitBranch,
		Layers,
		Plus,
		RefreshCw,
		Scale,
		Send,
		ShieldCheck,
		Sliders,
		Sparkles,
		Terminal,
		TrendingUp,
		Trophy,
		Undo2,
		X
	} from '@lucide/svelte';
	import { DEFAULT_KB_STRATEGIES, formatCreatedAt, inferSymbolFromConfig } from '#lib/utils/formatters.ts';

	let {
		topExperiments = $bindable<any[]>([]),
		leaderboardSource = $bindable<'all' | 'lab' | 'external' | 'studio'>('all'),
		onLoadInStudio,
		onAddAsSubStrategy,
		onOpenKnowledgeEntry,
		onMarkBest
	}: {
		topExperiments?: any[];
		leaderboardSource?: 'all' | 'lab' | 'external' | 'studio';
		onLoadInStudio: (exp: any) => void;
		onAddAsSubStrategy: (exp: any) => void;
		onOpenKnowledgeEntry: (entryId: string) => void;
		onMarkBest?: (runId: number) => void;
	} = $props();

	let isLeaderboardLoading = $state(false);
	let mobileLeaderboardFiltersOpen = $state(false);
	let selectedSort = $state('sharpe_ratio');
	let leaderboardBestOnly = $state(false);
	let leaderboardLimit = $state(50);
	let leaderboardStrategy = $state('all');
	let leaderboardPeriodPreset = $state('all');
	let leaderboardStartDate = $state('');
	let leaderboardEndDate = $state('');
	let leaderboardMinDays = $state(0);
	let expandedExpId = $state<number | string | null>(null);
	let copiedExpId = $state<number | string | null>(null);
	let activeLeaderboardFilterCount = $derived(
		(leaderboardPeriodPreset !== 'all' ? 1 : 0) +
			(leaderboardStartDate || leaderboardEndDate ? 1 : 0) +
			(leaderboardMinDays > 0 ? 1 : 0) +
			(leaderboardStrategy !== 'all' ? 1 : 0) +
			(leaderboardSource !== 'all' ? 1 : 0) +
			(leaderboardBestOnly ? 1 : 0)
	);
	let lineageCache = $state<Record<string, any[]>>({});
	let lineageLoading = $state<Record<string, boolean>>({});
	let selectedCompareRunIds = $state<number[]>([]);
	let isCompareMatrixOpen = $state(true);
	let regimeLoadingMap = $state<Record<number, boolean>>({});
	let isLeaderboardChatOpen = $state(false);
	let leaderboardChatMessages = $state<{ role: 'user' | 'assistant'; text: string; mode?: string }[]>([]);
	let leaderboardChatInput = $state('');
	let isLeaderboardChatLoading = $state(false);
	let leaderboardChatScrollArea = $state<HTMLDivElement | null>(null);
	let selectedCompareRuns = $derived(
		selectedCompareRunIds
			.map((id) => topExperiments.find((e) => Number(e.run_id) === Number(id)))
			.filter(Boolean)
	);

	async function loadTopExperiments() {
		isLeaderboardLoading = true;
		try {
			const params = new URLSearchParams({
				metric: selectedSort,
				limit: String(leaderboardLimit),
				source: leaderboardSource,
				best_only: String(leaderboardBestOnly),
				strategy: leaderboardStrategy
			});
			if (leaderboardStartDate) params.set('start_date', leaderboardStartDate);
			if (leaderboardEndDate) params.set('end_date', leaderboardEndDate);
			if (leaderboardMinDays > 0) params.set('min_days', String(leaderboardMinDays));

			const res = await fetch(`/api/experiments/top?${params.toString()}`);
			if (res.ok) {
				topExperiments = await res.json();
			}
		} catch (e) {
			console.warn('Backend not yet reachable on static build:', e);
		} finally {
			isLeaderboardLoading = false;
		}
	}

	$effect(() => {
		// Load on mount and whenever externally changed source prop updates
		const _src = leaderboardSource;
		loadTopExperiments();
	});

	function handlePeriodPresetChange(preset: string) {
		leaderboardPeriodPreset = preset;
		if (preset === 'all') {
			leaderboardStartDate = '';
			leaderboardEndDate = '';
		} else if (preset === '2024') {
			leaderboardStartDate = '2024-01-01';
			leaderboardEndDate = '2024-12-31';
		} else if (preset === '2023') {
			leaderboardStartDate = '2023-01-01';
			leaderboardEndDate = '2023-12-31';
		} else if (preset === 'last3y') {
			leaderboardStartDate = '2022-01-01';
			leaderboardEndDate = '2024-12-31';
		} else if (preset === 'last5y') {
			leaderboardStartDate = '2020-01-01';
			leaderboardEndDate = '2024-12-31';
		} else if (preset === 'full') {
			leaderboardStartDate = '2010-01-01';
			leaderboardEndDate = '2025-12-31';
		}
		loadTopExperiments();
	}

	function handleCustomDateInput() {
		leaderboardPeriodPreset = 'custom';
		loadTopExperiments();
	}

	function resetLeaderboardFilters() {
		leaderboardPeriodPreset = 'all';
		leaderboardStartDate = '';
		leaderboardEndDate = '';
		leaderboardMinDays = 0;
		leaderboardStrategy = 'all';
		leaderboardSource = 'all';
		leaderboardBestOnly = false;
		loadTopExperiments();
	}

	async function fetchHypothesisLineage(hypothesisId: string) {
		if (!hypothesisId || lineageCache[hypothesisId] || lineageLoading[hypothesisId]) return;
		lineageLoading = { ...lineageLoading, [hypothesisId]: true };
		try {
			const res = await fetch(`/api/experiments/lineage/${encodeURIComponent(hypothesisId)}`);
			if (res.ok) {
				const data = await res.json();
				lineageCache = { ...lineageCache, [hypothesisId]: Array.isArray(data) ? data : [] };
			}
		} catch (e) {
			console.warn('Could not fetch hypothesis lineage:', e);
		} finally {
			lineageLoading = { ...lineageLoading, [hypothesisId]: false };
		}
	}

	async function ensureRegimeForRuns(runIds: number[]) {
		const missing = runIds.filter((rid) => {
			if (!rid || regimeLoadingMap[rid]) return false;
			const exp = topExperiments.find((e) => Number(e.run_id) === Number(rid));
			return exp && !exp.regime_summary;
		});
		if (missing.length === 0) return;

		const nextLoading = { ...regimeLoadingMap };
		for (const rid of missing) nextLoading[rid] = true;
		regimeLoadingMap = nextLoading;

		try {
			const res = await fetch('/api/leaderboard/regime-analysis', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ run_ids: missing })
			});
			if (res.ok) {
				const data = await res.json();
				const regimes = data?.regimes || {};
				topExperiments = topExperiments.map((exp) => {
					const rid = Number(exp.run_id);
					const regRes = regimes[String(rid)];
					if (regRes && regRes.regime_summary) {
						return { ...exp, regime_summary: regRes.regime_summary, has_regime_cache: true };
					}
					return exp;
				});
			}
		} catch (e) {
			console.warn('Could not load regime analysis:', e);
		} finally {
			const doneLoading = { ...regimeLoadingMap };
			for (const rid of missing) doneLoading[rid] = false;
			regimeLoadingMap = doneLoading;
		}
	}

	function toggleCompareRun(runId: any) {
		const rid = Number(runId);
		if (!rid || Number.isNaN(rid)) return;
		if (selectedCompareRunIds.includes(rid)) {
			selectedCompareRunIds = selectedCompareRunIds.filter((id) => id !== rid);
		} else {
			selectedCompareRunIds = [...selectedCompareRunIds, rid];
			if (selectedCompareRunIds.length >= 2) {
				isCompareMatrixOpen = true;
				ensureRegimeForRuns(selectedCompareRunIds);
			}
		}
	}

	function getWorstShock(exp: any): { name: string; dd: number } | null {
		const shocks = exp?.shock_results;
		if (!Array.isArray(shocks) || shocks.length === 0) return null;
		let worst = shocks[0];
		for (const s of shocks) {
			if (Number(s?.max_drawdown_pct ?? 0) < Number(worst?.max_drawdown_pct ?? 0)) {
				worst = s;
			}
		}
		return {
			name: String(worst?.shock_name || 'Shock'),
			dd: Number(worst?.max_drawdown_pct ?? 0)
		};
	}

	async function sendLeaderboardChat(promptOverride?: string) {
		const msg = (promptOverride ?? leaderboardChatInput).trim();
		if (!msg || isLeaderboardChatLoading) return;
		if (!promptOverride) leaderboardChatInput = '';
		isLeaderboardChatOpen = true;
		leaderboardChatMessages = [...leaderboardChatMessages, { role: 'user', text: msg }];
		isLeaderboardChatLoading = true;

		try {
			const res = await fetch('/api/leaderboard/chat', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({
					message: msg,
					chat_history: leaderboardChatMessages.slice(0, -1).map((m) => ({
						role: m.role,
						content: m.text
					})),
					filters: {
						source: leaderboardSource,
						strategy: leaderboardStrategy,
						best_only: leaderboardBestOnly,
						start_date: leaderboardStartDate || null,
						end_date: leaderboardEndDate || null,
						min_days: leaderboardMinDays,
						sort_by: selectedSort,
						limit: leaderboardLimit
					},
					visible_run_ids: topExperiments.map((e) => Number(e.run_id)).filter((n) => !Number.isNaN(n) && n > 0),
					selected_run_ids: selectedCompareRunIds
				})
			});
			const data = await res.json();
			if (!res.ok) {
				leaderboardChatMessages = [
					...leaderboardChatMessages,
					{ role: 'assistant', text: `⚠️ Fehler: ${data?.detail || res.statusText}` }
				];
			} else {
				leaderboardChatMessages = [
					...leaderboardChatMessages,
					{ role: 'assistant', text: data?.reply || 'Keine Antwort erhalten.', mode: data?.mode }
				];
			}
		} catch (e: any) {
			leaderboardChatMessages = [
				...leaderboardChatMessages,
				{ role: 'assistant', text: `⚠️ Verbindungsfehler: ${e?.message || e}` }
			];
		} finally {
			isLeaderboardChatLoading = false;
			setTimeout(() => {
				if (leaderboardChatScrollArea) {
					leaderboardChatScrollArea.scrollTop = leaderboardChatScrollArea.scrollHeight;
				}
			}, 30);
		}
	}

	function toggleExpandRow(id: any, hypothesisId?: string, runId?: number) {
		const willExpand = expandedExpId !== id;
		expandedExpId = willExpand ? id : null;
		if (willExpand && hypothesisId) {
			fetchHypothesisLineage(hypothesisId);
		}
		if (willExpand && runId) {
			ensureRegimeForRuns([Number(runId)]);
		}
	}

	async function copyConfigJson(exp: any) {
		try {
			const cfg = exp.config || {};
			await navigator.clipboard.writeText(JSON.stringify(cfg, null, 2));
			const expKey = exp.run_id ?? exp.id ?? exp.hypothesis_id;
			copiedExpId = expKey;
			setTimeout(() => {
				if (copiedExpId === expKey) {
					copiedExpId = null;
				}
			}, 2000);
		} catch (err) {
			console.warn('Could not copy config JSON:', err);
		}
	}

	function getCoreParamPills(exp: any): { label: string; cls: string; tip?: string }[] {
		const cfg = exp.config || {};
		const pills: { label: string; cls: string; tip?: string }[] = [];

		if (Array.isArray(cfg.sub_strategies) && cfg.sub_strategies.length > 1) {
			const subs = cfg.sub_strategies;
			const fullTip = subs
				.map((s: any) => {
					const allocPct = Math.round(Number(s.allocation_pct ?? 0.5) * 100);
					const actTxt = Array.isArray(s.activation_rules) && s.activation_rules.length > 0 ? ` [${s.activation_rules.join(', ')}]` : '';
					return `${s.name || s.id} (${allocPct}%)${actTxt}`;
				})
				.join(' | ');
			const preview = subs
				.slice(0, 2)
				.map((s: any) => {
					const rawName = String(s.name || s.id || '').trim();
					const shortName = rawName.length > 22 ? `${rawName.slice(0, 21)}…` : rawName;
					return shortName;
				})
				.join(' + ');
			const rest = subs.length > 2 ? ` +${subs.length - 2}` : '';
			pills.push({
				label: `${subs.length} Sub-Strategien: ${preview}${rest}`,
				cls: 'bg-purple-500/15 text-purple-300 border-purple-500/30',
				tip: fullTip
			});
		}

		if (cfg.legs && Array.isArray(cfg.legs) && cfg.legs.length > 0) {
			if (cfg.legs.length === 1) {
				const l = cfg.legs[0];
				if (l.option_type === 'UNDERLYING') {
					pills.push({
						label: `${l.action || 'BUY'} Underlying`,
						cls: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
					});
				} else {
					const dte = l.target_dte ?? 30;
					const delta = l.target_delta ? `${Math.round(Math.abs(l.target_delta) * 100)}Δ` : '';
					const opt = l.option_type === 'P' ? 'Put' : 'Call';
					pills.push({
						label: `${dte} DTE${delta ? ` · ${delta}` : ''} ${opt}`,
						cls: 'bg-sky-500/10 text-sky-300 border-sky-500/30'
					});
				}
			} else if (cfg.legs.length === 2) {
				const shortLeg = cfg.legs.find((l: any) => l.action === 'SELL') || cfg.legs[0];
				const longLeg = cfg.legs.find((l: any) => l.action === 'BUY') || cfg.legs[1];
				const dte = shortLeg.target_dte ?? cfg.legs[0].target_dte ?? 30;
				const shortDelta = shortLeg.target_delta ? `${Math.round(Math.abs(shortLeg.target_delta) * 100)}Δ` : '';
				let wingText = '';
				if (longLeg?.strike_offset !== undefined && longLeg?.strike_offset !== null) {
					wingText = `${Math.abs(longLeg.strike_offset)}pt Wing`;
				} else if (longLeg?.target_delta) {
					wingText = `${Math.round(Math.abs(longLeg.target_delta) * 100)}Δ`;
				}
				pills.push({
					label: `${dte} DTE${shortDelta ? ` · ${shortDelta}` : ''}${wingText ? ` / ${wingText}` : ''}`,
					cls: 'bg-sky-500/10 text-sky-300 border-sky-500/30'
				});
			} else {
				const dte = cfg.legs[0].target_dte ?? 30;
				pills.push({
					label: `${dte} DTE · ${cfg.legs.length} Legs`,
					cls: 'bg-sky-500/10 text-sky-300 border-sky-500/30'
				});
			}
		}

		const er = cfg.exit_rules || {};
		const exitParts: string[] = [];
		if (er.profit_target_pct !== undefined && er.profit_target_pct !== null) {
			exitParts.push(`TP ${(er.profit_target_pct * 100).toFixed(0)}%`);
		}
		if (er.stop_loss_pct !== undefined && er.stop_loss_pct !== null) {
			exitParts.push(`SL ${(er.stop_loss_pct * 100).toFixed(0)}%`);
		}
		if (er.dte_limit !== undefined && er.dte_limit !== null && er.dte_limit > 0) {
			exitParts.push(`Exit ${er.dte_limit} DTE`);
		}
		if (exitParts.length > 0) {
			pills.push({
				label: exitParts.join(' · '),
				cls: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
			});
		}

		if (cfg.roll_rules && Array.isArray(cfg.roll_rules) && cfg.roll_rules.length > 0) {
			const r = cfg.roll_rules[0];
			const val = r.trigger_value !== undefined && r.trigger_value !== null ? ` ${r.trigger_value}` : '';
			pills.push({
				label: `Roll @ ${r.trigger_event}${val}`,
				cls: 'bg-purple-500/10 text-purple-300 border-purple-500/30'
			});
		}

		const ef = cfg.entry_filters || {};
		const filterParts: string[] = [];
		if (ef.custom_entry_rules && Array.isArray(ef.custom_entry_rules) && ef.custom_entry_rules.length > 0) {
			filterParts.push(ef.custom_entry_rules[0].slice(0, 18));
		}
		if (ef.distance_to_sma_atr_min !== undefined && ef.distance_to_sma_atr_min !== null) {
			filterParts.push(`SMA${ef.sma_period || 50} Trend`);
		}
		if (filterParts.length > 0) {
			pills.push({
				label: filterParts.join(' · '),
				cls: 'bg-amber-500/10 text-amber-300 border-amber-500/30'
			});
		}

		const stopParts: string[] = [];
		if (ef.min_days_between_entries) stopParts.push(`≥${ef.min_days_between_entries}d Abstand`);
		if (ef.max_entries_per_week) stopParts.push(`Max ${ef.max_entries_per_week}/Wo`);
		if (ef.max_entries_per_month) stopParts.push(`Max ${ef.max_entries_per_month}/Mo`);
		if (ef.cooldown_after_exit_days) stopParts.push(`Exit-CD ${ef.cooldown_after_exit_days}d`);
		if (ef.cooldown_after_loss_days) stopParts.push(`Loss-CD ${ef.cooldown_after_loss_days}d`);
		if (ef.min_spot_move_pct_since_last_entry !== undefined && ef.min_spot_move_pct_since_last_entry !== null) {
			stopParts.push(`Spot ≥${ef.min_spot_move_pct_since_last_entry}%`);
		}
		if (ef.require_signal_reset) stopParts.push('Signal-Reset');
		if (stopParts.length > 0) {
			pills.push({
				label: `🛑 ${stopParts.join(' · ')}`,
				cls: 'bg-rose-500/10 text-rose-300 border-rose-500/30'
			});
		}

		return pills;
	}

	async function markRunAsBest(runId: number) {
		try {
			const res = await fetch(`/api/experiments/mark-best/${runId}`, { method: 'POST' });
			if (res.ok) {
				loadTopExperiments();
				onMarkBest?.(runId);
			}
		} catch (e) {
			console.warn('Could not mark best run:', e);
		}
	}
</script>

<!-- Tab 3: Leaderboard & SQLite Store -->
<div class="w-full flex flex-col space-y-5 max-w-7xl mx-auto pb-16">
	<!-- Header & Interactive Filter Bar -->
	<div class="flex flex-col gap-3 border-b border-slate-800 pb-4">
		<!-- Top Bar: Title & Primary Controls -->
		<div class="flex flex-wrap items-center justify-between gap-3">
			<div>
				<h2 class="text-sm font-bold text-white flex items-center gap-2">
					<BarChart3 class="h-4 w-4 text-sky-400" />
					<span>Strategie-Leaderboard (Alle Runs & Backtest-Ergebnisse)</span>
				</h2>
				<p class="text-xs text-slate-400">Alle im Labor, über externe Agents sowie manuell im Studio durchgeführten Backtest-Runs & Strategie-Setups</p>
			</div>

			<div class="flex flex-wrap items-center gap-2 sm:gap-2.5 w-full md:w-auto">
				<!-- Source Filter Tabs -->
				<div class="flex items-center rounded-lg border border-slate-800 bg-slate-950 p-0.5">
					<button
						type="button"
						onclick={() => { leaderboardSource = 'all'; loadTopExperiments(); }}
						class="rounded-md px-2.5 py-1.5 sm:py-1 text-xs font-medium transition {leaderboardSource === 'all' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'}"
					>
						Alle ({topExperiments.length})
					</button>
					<button
						type="button"
						onclick={() => { leaderboardSource = 'lab'; loadTopExperiments(); }}
						class="flex items-center gap-1 rounded-md px-2.5 py-1.5 sm:py-1 text-xs font-medium transition {leaderboardSource === 'lab' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'}"
					>
						<Sparkles class="h-3 w-3" />
						<span>Labor</span>
					</button>
					<button
						type="button"
						onclick={() => { leaderboardSource = 'external'; loadTopExperiments(); }}
						class="flex items-center gap-1 rounded-md px-2.5 py-1.5 sm:py-1 text-xs font-medium transition {leaderboardSource === 'external' ? 'bg-emerald-600 text-white' : 'text-slate-400 hover:text-white'}"
					>
						<Bot class="h-3 w-3" />
						<span>Agent</span>
					</button>
					<button
						type="button"
						onclick={() => { leaderboardSource = 'studio'; loadTopExperiments(); }}
						class="flex items-center gap-1 rounded-md px-2.5 py-1.5 sm:py-1 text-xs font-medium transition {leaderboardSource === 'studio' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'}"
					>
						<Sliders class="h-3 w-3" />
						<span>Studio</span>
					</button>
				</div>

				<!-- Mobile Collapsible Filter Toggle (< md) -->
				<button
					type="button"
					onclick={() => (mobileLeaderboardFiltersOpen = !mobileLeaderboardFiltersOpen)}
					class="md:hidden ml-auto flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 transition"
				>
					<Filter class="h-3.5 w-3.5 text-sky-400" />
					<span>Filter</span>
					{#if activeLeaderboardFilterCount > 0}
						<span class="rounded-full bg-sky-600 px-1.5 py-0.5 text-[10px] font-bold text-white leading-none">
							{activeLeaderboardFilterCount}
						</span>
					{/if}
					{#if mobileLeaderboardFiltersOpen}
						<ChevronUp class="h-3.5 w-3.5 text-slate-400" />
					{:else}
						<ChevronDown class="h-3.5 w-3.5 text-slate-400" />
					{/if}
				</button>

				<!-- Only Best per Session Checkbox -->
				<label class="{mobileLeaderboardFiltersOpen ? 'flex' : 'hidden md:flex'} items-center gap-1.5 cursor-pointer text-xs text-slate-300 bg-slate-900 border border-slate-800 px-2.5 py-1.5 sm:px-2 sm:py-1 rounded-lg">
					<input
						type="checkbox"
						bind:checked={leaderboardBestOnly}
						onchange={loadTopExperiments}
						class="rounded border-slate-700 bg-slate-950 text-sky-500 focus:ring-0"
					/>
					<span class="text-[11px] font-medium flex items-center gap-1">
						<Trophy class="h-3 w-3 text-amber-400" />
						<span>Nur Session-Beste</span>
					</span>
				</label>

				<!-- Sort Select -->
				<div class="{mobileLeaderboardFiltersOpen ? 'flex' : 'hidden md:flex'} items-center gap-1 text-xs text-slate-400">
					<span>Sortierung:</span>
					<select
						bind:value={selectedSort}
						onchange={loadTopExperiments}
						class="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 sm:py-1 text-xs text-white"
					>
						<option value="sharpe_ratio">Sharpe Ratio</option>
						<option value="sortino_ratio">Sortino Ratio</option>
						<option value="cagr">CAGR (%)</option>
						<option value="max_drawdown_pct">Niedrigster MaxDD</option>
						<option value="win_rate">Win Rate (%)</option>
						<option value="total_return_pct">Total Return (%)</option>
						<option value="created_at">Neueste zuerst</option>
					</select>
				</div>

				<!-- Limit Select -->
				<div class="{mobileLeaderboardFiltersOpen ? 'flex' : 'hidden md:flex'} items-center gap-1 text-xs text-slate-400">
					<span>Limit:</span>
					<select
						bind:value={leaderboardLimit}
						onchange={loadTopExperiments}
						class="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 sm:py-1 text-xs text-white"
					>
						<option value={10}>10</option>
						<option value={25}>25</option>
						<option value={50}>50</option>
						<option value={100}>100</option>
					</select>
				</div>

				<!-- Leaderboard Chat Toggle -->
				<button
					type="button"
					onclick={() => (isLeaderboardChatOpen = !isLeaderboardChatOpen)}
					class="flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 sm:py-1 text-xs font-semibold transition {isLeaderboardChatOpen ? 'border-sky-500 bg-sky-600 text-white' : 'border-slate-700 bg-slate-900 text-slate-200 hover:bg-slate-800'}"
				>
					<Bot class="h-3.5 w-3.5 {isLeaderboardChatOpen ? 'text-white' : 'text-sky-400'}" />
					<span>Chat</span>
					{#if selectedCompareRuns.length >= 2}
						<span class="rounded-full bg-emerald-500/20 border border-emerald-400/40 px-1.5 py-0.5 text-[9px] font-bold text-emerald-200 leading-none">
							{selectedCompareRuns.length} Runs
						</span>
					{/if}
				</button>
			</div>
		</div>

		<!-- Second Row: Time Horizon & Parameter Filtering Bar -->
		<div class="{mobileLeaderboardFiltersOpen ? 'flex' : 'hidden md:flex'} flex-wrap items-center justify-between gap-2.5 pt-1 text-xs text-slate-400">
			<div class="flex flex-wrap items-center gap-2 w-full md:w-auto">
				<!-- Time Horizon Presets -->
				<div class="flex items-center gap-1">
					<Calendar class="h-3.5 w-3.5 text-sky-400" />
					<span>Zeitfenster:</span>
					<select
						value={leaderboardPeriodPreset}
						onchange={(e) => handlePeriodPresetChange(e.currentTarget.value)}
						class="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 sm:py-1 text-xs text-white"
					>
						<option value="all">Alle Zeiträume</option>
						<option value="2024">2024 (01/24 - 12/24)</option>
						<option value="2023">2023 (01/23 - 12/23)</option>
						<option value="last3y">Letzte 3 Jahre (2022-2024)</option>
						<option value="last5y">Letzte 5 Jahre (2020-2024)</option>
						<option value="full">Full History (2010-2025)</option>
						<option value="custom">Freie Datumswahl</option>
					</select>
				</div>

				<!-- Manual Date Inputs (From / To) -->
				<div class="flex flex-wrap items-center gap-1.5 bg-slate-900/90 border border-slate-800 rounded-lg px-2 py-1 sm:py-0.5 w-full sm:w-auto">
					<span class="text-[11px] text-slate-400">Von:</span>
					<input
						type="date"
						bind:value={leaderboardStartDate}
						onchange={handleCustomDateInput}
						class="bg-transparent border-0 text-slate-200 text-xs p-0.5 focus:ring-0 focus:outline-none min-w-0 flex-1 sm:flex-initial sm:w-28 font-mono"
					/>
					<span class="text-[11px] text-slate-500">&rarr;</span>
					<span class="text-[11px] text-slate-400">Bis:</span>
					<input
						type="date"
						bind:value={leaderboardEndDate}
						onchange={handleCustomDateInput}
						class="bg-transparent border-0 text-slate-200 text-xs p-0.5 focus:ring-0 focus:outline-none min-w-0 flex-1 sm:flex-initial sm:w-28 font-mono"
					/>
				</div>

				<!-- Minimum Test Duration Filter -->
				<div class="flex items-center gap-1">
					<Clock class="h-3.5 w-3.5 text-amber-400" />
					<span>Mindestdauer:</span>
					<select
						bind:value={leaderboardMinDays}
						onchange={loadTopExperiments}
						class="rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 sm:py-1 text-xs text-white"
					>
						<option value={0}>Alle Laufzeiten</option>
						<option value={30}>&ge; 1 Monat (30 Tage)</option>
						<option value={90}>&ge; 3 Monate (90 Tage)</option>
						<option value={180}>&ge; 6 Monate (180 Tage)</option>
						<option value={365}>&ge; 1 Jahr (365 Tage)</option>
						<option value={1095}>&ge; 3 Jahre</option>
						<option value={1825}>&ge; 5 Jahre</option>
						<option value={3650}>&ge; 10 Jahre</option>
					</select>
				</div>

				<!-- Strategy Filter Select -->
				<div class="flex items-center gap-1">
					<Filter class="h-3.5 w-3.5 text-sky-400" />
					<span>Strategie:</span>
					<select
						bind:value={leaderboardStrategy}
						onchange={loadTopExperiments}
						class="rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 sm:py-1 text-xs text-white"
					>
						<option value="all">Alle Strategien</option>
						{#each DEFAULT_KB_STRATEGIES.filter((s) => s.slug !== '_global') as st}
							<option value={st.slug}>{st.label}</option>
						{/each}
					</select>
				</div>
			</div>

			<!-- Reset Filters Button if any filter active -->
			{#if leaderboardPeriodPreset !== 'all' || leaderboardStartDate || leaderboardEndDate || leaderboardMinDays > 0 || leaderboardStrategy !== 'all' || leaderboardSource !== 'all' || leaderboardBestOnly}
				<button
					type="button"
					onclick={resetLeaderboardFilters}
					class="flex items-center gap-1 text-[11px] text-slate-400 hover:text-amber-400 transition underline underline-offset-2 ml-auto"
				>
					<Undo2 class="h-3 w-3" />
					<span>Filter zurücksetzen</span>
				</button>
			{/if}
		</div>
	</div>

	{#snippet experimentDetailsDrawer(exp: any, expKey: any)}
		<div class="space-y-4 rounded-xl border border-slate-800/90 bg-slate-900/90 p-3.5 sm:p-4 text-xs font-sans">
			<!-- Drawer Header Bar -->
			<div class="flex flex-wrap items-center justify-between gap-2.5 border-b border-slate-800 pb-2.5">
				<div class="flex flex-wrap items-center gap-2">
					<Sliders class="h-4 w-4 text-sky-400" />
					<span class="font-bold text-slate-100">Vollständige Konfiguration & Parameter</span>
					<span class="rounded bg-indigo-500/15 border border-indigo-500/30 px-1.5 py-0.5 font-mono text-[10px] font-bold text-indigo-300">
						{exp.config?.symbol || inferSymbolFromConfig(exp.config)}
					</span>
					<span class="text-[11px] text-slate-400 font-mono">({exp.strategy_label || exp.strategy_type || 'Custom'})</span>
					{#if exp.created_at}
						<span class="text-[11px] text-slate-500 font-mono" title={exp.created_at}>
							&bull; Erstellt: {formatCreatedAt(exp.created_at)}
						</span>
					{/if}
				</div>
				<div class="flex flex-wrap items-center gap-2 font-sans">
					<button
						type="button"
						onclick={() => copyConfigJson(exp)}
						class="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 sm:py-1 text-xs font-medium text-slate-200 hover:bg-slate-700 hover:text-white transition"
					>
						{#if copiedExpId === expKey}
							<Check class="h-3.5 w-3.5 text-emerald-400" />
							<span class="text-emerald-400">Kopiert!</span>
						{:else}
							<Copy class="h-3.5 w-3.5 text-slate-400" />
							<span>JSON kopieren</span>
						{/if}
					</button>
					<button
						type="button"
						onclick={() => onAddAsSubStrategy(exp)}
						class="flex items-center gap-1.5 rounded-lg border border-purple-500/40 bg-purple-600/20 px-2.5 py-1.5 sm:py-1 text-xs font-semibold text-purple-200 hover:bg-purple-600 hover:text-white transition"
					>
						<Plus class="h-3.5 w-3.5" />
						<span>+ Als Sub-Strategie</span>
					</button>
					<button
						type="button"
						onclick={() => onLoadInStudio(exp)}
						class="flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 sm:py-1 text-xs font-semibold text-white hover:bg-sky-500 transition"
					>
						<Sliders class="h-3.5 w-3.5" />
						<span>Im Studio laden</span>
					</button>
				</div>
			</div>

			<!-- 4-Card Responsive Parameter Grid -->
			<div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
				<!-- Card 1: Setup & Legs -->
				<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2">
					<div class="font-bold text-sky-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
						<Layers class="h-3.5 w-3.5" />
						<span>Setup & Legs</span>
					</div>
					{#if exp.config?.sub_strategies && exp.config.sub_strategies.length > 1}
						<div class="space-y-1.5 font-mono text-[11px] mb-2">
							{#each exp.config.sub_strategies as s}
								<div class="rounded bg-purple-950/30 border border-purple-500/30 p-1.5 space-y-0.5">
									<div class="flex items-center justify-between gap-2">
										<span class="font-bold text-purple-300 font-sans">🧩 {s.name || s.id}</span>
										<span class="text-emerald-300">{Math.round((s.allocation_pct ?? 0.5) * 100)}% Allokation</span>
									</div>
									{#if Array.isArray(s.activation_rules) && s.activation_rules.length > 0}
										<div class="text-[10px] text-amber-300">Regime: {s.activation_rules.join(' & ')}</div>
									{/if}
								</div>
							{/each}
						</div>
					{/if}
					{#if exp.config?.legs && exp.config.legs.length > 0}
						<div class="space-y-1.5 font-mono text-[11px]">
							{#each exp.config.legs as leg}
								<div class="rounded bg-slate-900 border border-slate-800/80 p-1.5 flex items-center justify-between gap-2">
									<div class="flex items-center gap-1.5">
										<span class="font-bold {leg.action === 'SELL' ? 'text-rose-400' : 'text-emerald-400'}">
											{leg.action}
										</span>
										<span class="text-slate-200">{leg.option_type === 'P' ? 'PUT' : leg.option_type === 'UNDERLYING' ? 'UNDERLYING' : 'CALL'}</span>
										<span class="text-slate-400">({leg.contracts || 1}x)</span>
									</div>
									<div class="text-right text-[10px] text-slate-300">
										{#if leg.option_type !== 'UNDERLYING'}
											{#if leg.strike_offset !== undefined && leg.strike_offset !== null}
												<span>Offset: {leg.strike_offset > 0 ? `+${leg.strike_offset}` : leg.strike_offset}</span>
											{:else if leg.target_delta}
												<span>Delta: {leg.target_delta}</span>
											{/if}
											<span class="text-slate-500 ml-1">&bull; {leg.target_dte} DTE</span>
										{/if}
									</div>
								</div>
							{/each}
						</div>
					{:else}
						<div class="text-slate-500 italic text-[11px]">Keine Legs definiert</div>
					{/if}
				</div>

				<!-- Card 2: Entry-Regeln & Filter -->
				<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2">
					<div class="font-bold text-amber-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
						<Filter class="h-3.5 w-3.5" />
						<span>Entry & Filter</span>
					</div>
					<div class="space-y-1 text-[11px]">
						<div>
							<span class="text-slate-400">Tage:</span>
							<span class="text-slate-200 ml-1 font-mono">
								{#if exp.config?.entry_filters?.weekdays && exp.config.entry_filters.weekdays.length > 0}
									{exp.config.entry_filters.weekdays.map((d: number) => ['Mo','Di','Mi','Do','Fr','Sa','So'][d]).join(', ')}
								{:else}
									Alle Tage
								{/if}
							</span>
						</div>
						{#if exp.config?.entry_filters?.min_underlying_price}
							<div>
								<span class="text-slate-400">Min. Kurs:</span>
								<span class="text-slate-200 ml-1 font-mono">${exp.config.entry_filters.min_underlying_price}</span>
							</div>
						{/if}
						{#if exp.config?.entry_filters?.min_entry_premium}
							<div>
								<span class="text-slate-400">Min. Prämie:</span>
								<span class="text-slate-200 ml-1 font-mono">${exp.config.entry_filters.min_entry_premium}</span>
							</div>
						{/if}
						{#if exp.config?.entry_filters?.distance_to_sma_atr_min !== undefined && exp.config?.entry_filters?.distance_to_sma_atr_min !== null}
							<div>
								<span class="text-slate-400">SMA/ATR:</span>
								<span class="text-slate-200 ml-1 font-mono">SMA({exp.config.entry_filters.sma_period || 50}) / ATR({exp.config.entry_filters.atr_period || 14})</span>
							</div>
						{/if}
						{#if exp.config?.entry_filters?.min_days_between_entries}
							<div>
								<span class="text-slate-400">Entry-Abstand:</span>
								<span class="text-slate-200 ml-1 font-mono">min. {exp.config.entry_filters.min_days_between_entries}d</span>
							</div>
						{/if}
						{#if exp.config?.entry_filters?.max_entries_per_week}
							<div>
								<span class="text-slate-400">Max / Woche:</span>
								<span class="text-slate-200 ml-1 font-mono">{exp.config.entry_filters.max_entries_per_week}</span>
							</div>
						{/if}
						{#if exp.config?.entry_filters?.max_entries_per_month}
							<div>
								<span class="text-slate-400">Max / Monat:</span>
								<span class="text-slate-200 ml-1 font-mono">{exp.config.entry_filters.max_entries_per_month}</span>
							</div>
						{/if}
						{#if exp.config?.entry_filters?.cooldown_after_exit_days}
							<div>
								<span class="text-slate-400">Exit-Cooldown:</span>
								<span class="text-slate-200 ml-1 font-mono">{exp.config.entry_filters.cooldown_after_exit_days}d</span>
							</div>
						{/if}
						{#if exp.config?.entry_filters?.cooldown_after_loss_days}
							<div>
								<span class="text-slate-400">Verlust-Cooldown:</span>
								<span class="text-slate-200 ml-1 font-mono">{exp.config.entry_filters.cooldown_after_loss_days}d</span>
							</div>
						{/if}
						{#if exp.config?.entry_filters?.min_spot_move_pct_since_last_entry !== undefined && exp.config?.entry_filters?.min_spot_move_pct_since_last_entry !== null}
							<div>
								<span class="text-slate-400">Min. Kursabstand:</span>
								<span class="text-slate-200 ml-1 font-mono">{exp.config.entry_filters.min_spot_move_pct_since_last_entry}%</span>
							</div>
						{/if}
						{#if exp.config?.entry_filters?.require_signal_reset}
							<div>
								<span class="text-slate-400">Signal-Reset:</span>
								<span class="text-sky-300 ml-1 font-mono">Aktiv</span>
							</div>
						{/if}
						{#if exp.config?.entry_filters?.custom_entry_rules && exp.config.entry_filters.custom_entry_rules.length > 0}
							<div class="pt-1">
								<span class="text-slate-400 block mb-0.5">Custom Entry Rules:</span>
								<div class="space-y-1">
									{#each exp.config.entry_filters.custom_entry_rules as r}
										<span class="block rounded bg-slate-900 border border-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">{r}</span>
									{/each}
								</div>
							</div>
						{/if}
					</div>
				</div>

				<!-- Card 3: Exit- & Roll-Regeln -->
				<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2">
					<div class="font-bold text-emerald-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
						<ShieldCheck class="h-3.5 w-3.5" />
						<span>Exit & Rolling</span>
					</div>
					<div class="space-y-1 text-[11px]">
						<div>
							<span class="text-slate-400">Take Profit:</span>
							<span class="text-emerald-400 ml-1 font-mono">
								{exp.config?.exit_rules?.profit_target_pct !== undefined && exp.config?.exit_rules?.profit_target_pct !== null ? `${(exp.config.exit_rules.profit_target_pct * 100).toFixed(0)}%` : '-'}
							</span>
						</div>
						<div>
							<span class="text-slate-400">Stop Loss:</span>
							<span class="text-rose-400 ml-1 font-mono">
								{exp.config?.exit_rules?.stop_loss_pct !== undefined && exp.config?.exit_rules?.stop_loss_pct !== null ? `${(exp.config.exit_rules.stop_loss_pct * 100).toFixed(0)}%` : '-'}
							</span>
						</div>
						<div>
							<span class="text-slate-400">DTE Exit:</span>
							<span class="text-slate-200 ml-1 font-mono">
								{exp.config?.exit_rules?.dte_limit !== undefined && exp.config?.exit_rules?.dte_limit !== null ? `${exp.config.exit_rules.dte_limit} DTE` : '-'}
							</span>
						</div>
						{#if exp.config?.roll_rules && exp.config.roll_rules.length > 0}
							<div class="pt-1">
								<span class="text-slate-400 block mb-0.5">Roll-Regeln ({exp.config.roll_rules.length}):</span>
								<div class="space-y-1">
									{#each exp.config.roll_rules as rr}
										<div class="rounded bg-slate-900 border border-slate-800 p-1 font-mono text-[10px] text-purple-300">
											{rr.trigger_event}{rr.trigger_value !== undefined && rr.trigger_value !== null ? ` ${rr.trigger_value}` : ''} &rarr; {rr.roll_action}
										</div>
									{/each}
								</div>
							</div>
						{/if}
					</div>
				</div>

				<!-- Card 4: Kapital & Portfolio -->
				<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2">
					<div class="font-bold text-sky-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
						<DollarSign class="h-3.5 w-3.5" />
						<span>Kapital & Sizing</span>
					</div>
					<div class="space-y-1 text-[11px]">
						<div>
							<span class="text-slate-400">Startkapital:</span>
							<span class="text-slate-200 ml-1 font-mono">${(exp.config?.initial_capital || 100000).toLocaleString()}</span>
						</div>
						<div>
							<span class="text-slate-400">Sizing:</span>
							<span class="text-slate-200 ml-1 font-mono">
								{#if exp.config?.sizing_mode === 'RISK_PCT'}
									Risk {((exp.config.risk_pct || 0.02) * 100).toFixed(1)}%
								{:else if exp.config?.sizing_mode === 'STATIC' || exp.config?.sizing_mode === 'FIXED_CONTRACTS'}
									STATIC ({(exp.config.legs || []).map((l: any) => l.contracts ?? 1).join(':') || exp.config.fixed_contracts || 1} Kontrakte)
								{:else}
									{exp.config?.sizing_mode || 'Risk 2%'}
								{/if}
							</span>
						</div>
						<div>
							<span class="text-slate-400">Margin:</span>
							<span class="text-slate-200 ml-1 font-mono">
								{exp.config?.margin_mode || 'PORTFOLIO'} (Max {((exp.config?.max_margin_usage_pct || 0.70) * 100).toFixed(0)}%)
							</span>
						</div>
						<div>
							<span class="text-slate-400">Slippage / Sharpe:</span>
							<span class="text-slate-200 ml-1 font-mono">${exp.config?.slippage ?? 0.05} &bull; {exp.config?.sharpe_frequency || 'DAILY'}</span>
						</div>
					</div>
				</div>
			</div>

			<!-- Regime-Aufschlüsselung (VIX & Trend SMA200 + Active Days) -->
			{#if (exp.run_id && regimeLoadingMap[Number(exp.run_id)]) || exp.regime_summary}
				{@const regSum = exp.regime_summary}
				{@const isRegLoading = exp.run_id ? regimeLoadingMap[Number(exp.run_id)] : false}
				<div class="rounded-lg border border-slate-800 bg-slate-950/75 p-3 space-y-2.5">
					<div class="flex flex-wrap items-center justify-between gap-2">
						<div class="font-bold text-cyan-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
							<TrendingUp class="h-3.5 w-3.5" />
							<span>Regime-Performance (Tages- / Halte-Ebene)</span>
						</div>
						{#if regSum?.active_days_benchmark}
							<div class="flex flex-wrap items-center gap-2 font-mono text-[10px] text-slate-300">
								<span class="rounded bg-slate-900 border border-slate-800 px-2 py-0.5">
									Investiert: <strong class="text-white">{regSum.active_days_benchmark.time_in_market_pct}%</strong>
								</span>
								<span class="rounded bg-slate-900 border border-slate-800 px-2 py-0.5">
									Sharpe (investiert): <strong class="text-cyan-400">{regSum.active_days_benchmark.strategy_sharpe_while_invested}</strong>
									<span class="text-slate-500"> vs SPX {regSum.active_days_benchmark.benchmark_sharpe_while_invested}</span>
								</span>
							</div>
						{/if}
					</div>

					{#if isRegLoading && !regSum}
						<div class="flex items-center gap-2 text-xs text-slate-400 py-2">
							<RefreshCw class="h-3.5 w-3.5 animate-spin text-cyan-400" />
							<span>Berechne Regime-Aufschlüsselung (VIX &amp; SMA200)...</span>
						</div>
					{:else if regSum}
						<div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2">
							{#each [
								{ key: 'vix_lt_15', label: 'VIX < 15 (Ruhig)', src: regSum.vix_regime_breakdown?.vix_lt_15 },
								{ key: 'vix_15_25', label: 'VIX 15–25 (Normal)', src: regSum.vix_regime_breakdown?.vix_15_25 },
								{ key: 'vix_gte_25', label: 'VIX ≥ 25 (Stress)', src: regSum.vix_regime_breakdown?.vix_gte_25 },
								{ key: 'above_sma200', label: '≥ SMA200 (Bull)', src: regSum.trend_regime_breakdown?.above_sma200 },
								{ key: 'below_sma200', label: '< SMA200 (Bear)', src: regSum.trend_regime_breakdown?.below_sma200 }
							] as regItem}
								{#if regItem.src}
									<div class="rounded border border-slate-800 bg-slate-900/90 p-2 space-y-1">
										<div class="flex items-center justify-between gap-1">
											<span class="font-semibold text-[11px] text-slate-200 truncate">{regItem.label}</span>
											<span class="font-mono text-[10px] text-slate-500">{regItem.src.strategy_time_in_market_pct}% aktiv</span>
										</div>
										<div class="flex items-center justify-between font-mono text-[11px] pt-1 border-t border-slate-800/80">
											<span class="{regItem.src.strategy_return_pct >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}">
												{regItem.src.strategy_return_pct >= 0 ? '+' : ''}{regItem.src.strategy_return_pct}%
											</span>
											<span class="text-sky-400">SR {regItem.src.strategy_sharpe}</span>
											<span class="text-rose-400">DD {regItem.src.strategy_max_drawdown_pct ?? 0}%</span>
										</div>
									</div>
								{/if}
							{/each}
						</div>
					{/if}
				</div>
			{/if}

			<!-- Shock Stress Tests (falls vorhanden) -->
			{#if exp.shock_results && exp.shock_results.length > 0}
				<div class="rounded-lg border border-slate-800 bg-slate-950/75 p-3 space-y-2">
					<div class="font-bold text-amber-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
						<Flame class="h-3.5 w-3.5" />
						<span>Krisen- & Shock Stress-Tests ({exp.shock_results.length})</span>
					</div>
					<div class="grid grid-cols-1 md:grid-cols-3 gap-2">
						{#each exp.shock_results as sr}
							<div class="rounded border border-slate-800 bg-slate-900/90 p-2.5 space-y-1">
								<div class="flex items-center justify-between gap-2">
									<span class="font-semibold text-slate-200 text-[11px] truncate">{sr.shock_name}</span>
									<span class="text-[10px] font-mono text-slate-400">{sr.trades_count ?? 0} Trades</span>
								</div>
								<div class="text-[10px] font-mono text-slate-500">{sr.start_date} &rarr; {sr.end_date}</div>
								<div class="flex items-center justify-between pt-1 border-t border-slate-800/80 font-mono text-[11px]">
									<span class="{sr.return_pct >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}">
										Ret: {sr.return_pct >= 0 ? '+' : ''}{Number(sr.return_pct ?? 0).toFixed(1)}%
									</span>
									<span class="text-rose-400">
										MaxDD: {Number(sr.max_drawdown_pct ?? 0).toFixed(1)}%
									</span>
								</div>
							</div>
						{/each}
					</div>
				</div>
			{/if}

			<!-- Mutations-Stammbaum (Lineage) -->
			{#if exp.hypothesis_id}
				{@const lineageNodes = lineageCache[exp.hypothesis_id] || []}
				<div class="rounded-lg border border-slate-800 bg-slate-950/75 p-3 space-y-2">
					<div class="flex items-center justify-between gap-2">
						<span class="font-bold text-purple-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
							<GitBranch class="h-3.5 w-3.5" />
							<span>Mutations-Stammbaum (Lineage)</span>
						</span>
						{#if lineageLoading[exp.hypothesis_id]}
							<span class="text-[10px] text-slate-400 italic">Lade Lineage...</span>
						{/if}
					</div>
					{#if !lineageLoading[exp.hypothesis_id] && lineageNodes.length > 0}
						<div class="flex flex-col gap-1.5">
							{#each lineageNodes as node, idx}
								{@const nodeWr = node.win_rate !== undefined && node.win_rate !== null ? (node.win_rate > 1 ? node.win_rate : node.win_rate * 100) : null}
								<div class="flex flex-wrap items-center justify-between gap-2 rounded border px-2.5 py-1.5 text-[11px] {node.id === exp.hypothesis_id ? 'border-purple-500/50 bg-purple-950/20' : 'border-slate-800 bg-slate-900/70'}">
									<div class="flex items-center gap-2 min-w-0 flex-1">
										<span class="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] font-bold {node.id === exp.hypothesis_id ? 'text-purple-300' : 'text-slate-300'}">
											{#if idx > 0}&rarr; {/if}Gen {node.generation ?? idx}
										</span>
										{#if node.run_id}
											<span class="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-sky-300 border border-slate-700">
												Run #{node.run_id}
											</span>
										{/if}
										<span class="text-slate-200 truncate">{node.hypothesis_text}</span>
									</div>
									<div class="flex items-center gap-2 font-mono text-[10px] flex-shrink-0">
										{#if node.sharpe_ratio !== undefined && node.sharpe_ratio !== null}
											<span class="text-sky-400">SR {Number(node.sharpe_ratio).toFixed(2)}</span>
										{/if}
										{#if node.cagr !== undefined && node.cagr !== null}
											<span class="text-emerald-400">CAGR {Number(node.cagr).toFixed(1)}%</span>
										{/if}
										{#if node.max_drawdown_pct !== undefined && node.max_drawdown_pct !== null}
											<span class="text-rose-400">DD {Number(node.max_drawdown_pct).toFixed(1)}%</span>
										{/if}
										{#if nodeWr !== null}
											<span class="text-amber-400">WR {nodeWr.toFixed(0)}%</span>
										{/if}
									</div>
								</div>
							{/each}
						</div>
					{:else if !lineageLoading[exp.hypothesis_id]}
						<div class="text-[10px] text-slate-500 italic">Keine verknüpften Vorgänger-Generationen vorhanden.</div>
					{/if}
				</div>
			{/if}

			<!-- Policy Code if custom -->
			{#if exp.policy_code || exp.config?.policy_code}
				<div class="rounded-lg border border-slate-800 bg-slate-950/80 p-3 space-y-1.5">
					<div class="flex items-center justify-between text-[11px]">
						<span class="font-bold text-purple-400 flex items-center gap-1.5 uppercase tracking-wider">
							<Terminal class="h-3.5 w-3.5" />
							<span>Synthetisierter Policy Code</span>
						</span>
					</div>
					<pre class="max-h-48 overflow-y-auto rounded bg-slate-900/90 p-2 font-mono text-[10px] text-slate-300 border border-slate-800">{exp.policy_code || exp.config?.policy_code}</pre>
				</div>
			{/if}
		</div>
	{/snippet}

	<!-- Sticky/Compact Selection Action Bar & N-Run Comparison Matrix -->
	{#if selectedCompareRunIds.length > 0}
		<div class="rounded-xl border border-emerald-500/40 bg-slate-900/95 p-3 shadow-lg space-y-3">
			<div class="flex flex-wrap items-center justify-between gap-2">
				<div class="flex flex-wrap items-center gap-2 text-xs">
					<Scale class="h-4 w-4 text-emerald-400" />
					<span class="font-bold text-slate-100">
						{selectedCompareRuns.length} {selectedCompareRuns.length === 1 ? 'Run' : 'Runs'} ausgewählt
					</span>
					<div class="flex flex-wrap items-center gap-1 font-mono text-[10px]">
						{#each selectedCompareRuns as sExp}
							<span class="inline-flex items-center gap-1 rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 text-emerald-300">
								#{sExp.run_id}
								<button
									type="button"
									onclick={() => toggleCompareRun(sExp.run_id)}
									class="hover:text-white"
									title="Entfernen"
								>
									<X class="h-2.5 w-2.5" />
								</button>
							</span>
						{/each}
					</div>
					{#if selectedCompareRuns.length === 1}
						<span class="text-[11px] text-slate-400">Noch mindestens 1 Run für den Vergleich anhaken</span>
					{/if}
				</div>
				<div class="flex flex-wrap items-center gap-1.5">
					{#if selectedCompareRuns.length >= 2}
						<button
							type="button"
							onclick={() => (isCompareMatrixOpen = !isCompareMatrixOpen)}
							class="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-700 transition"
						>
							{isCompareMatrixOpen ? 'Matrix einklappen' : 'Matrix öffnen'}
						</button>
						<button
							type="button"
							onclick={() => {
								isLeaderboardChatOpen = true;
								if (leaderboardChatMessages.length === 0) {
									sendLeaderboardChat(`Vergleiche die ausgewählten Runs (${selectedCompareRuns.map((r) => '#' + r.run_id).join(', ')}) inkl. Sortino, Shock-Tests und Regime-Stabilität.`);
								}
							}}
							class="flex items-center gap-1 rounded-lg bg-sky-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-sky-500 transition"
						>
							<Bot class="h-3.5 w-3.5" />
							<span>Im Chat vergleichen</span>
						</button>
					{/if}
					<button
						type="button"
						onclick={() => (selectedCompareRunIds = [])}
						class="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-400 hover:text-white transition"
					>
						Auswahl leeren
					</button>
				</div>
			</div>

			<!-- Kompakte N-Run Vergleichs-Matrix -->
			{#if selectedCompareRuns.length >= 2 && isCompareMatrixOpen}
				{@const bestSharpe = Math.max(...selectedCompareRuns.map((r) => Number(r.sharpe_ratio ?? -999)))}
				{@const bestSortino = Math.max(...selectedCompareRuns.map((r) => Number(r.sortino_ratio ?? -999)))}
				{@const bestDd = Math.max(...selectedCompareRuns.map((r) => Number(r.max_drawdown_pct ?? -999)))}

				<!-- Mobile Compact Comparison Cards (< md) -->
				<div class="md:hidden space-y-2">
					{#each selectedCompareRuns as cExp}
						{@const cPills = getCoreParamPills(cExp)}
						{@const wShock = getWorstShock(cExp)}
						{@const reg = cExp.regime_summary}
						{@const isRegBusy = cExp.run_id ? regimeLoadingMap[Number(cExp.run_id)] : false}
						<div class="rounded-lg border border-slate-800 bg-slate-950/90 p-2.5 space-y-2 text-[11px]">
							<div class="flex items-center justify-between gap-2">
								<span class="font-mono font-bold text-slate-100">Run #{cExp.run_id} <span class="text-slate-400 font-normal">({cExp.strategy_label || cExp.strategy_type})</span></span>
								{#if wShock}
									<span class="font-mono text-[10px] text-rose-400">Worst Shock: {wShock.dd.toFixed(1)}%</span>
								{/if}
							</div>
							{#if cPills.length > 0}
								<div class="flex flex-wrap gap-1 font-mono text-[9px]">
									{#each cPills as p}
										<span class="rounded border px-1 py-0.5 {p.cls}">{p.label}</span>
									{/each}
								</div>
							{/if}
							<div class="grid grid-cols-5 gap-1 rounded bg-slate-900/90 p-1.5 text-center font-mono text-[10px]">
								<div>
									<span class="block font-sans text-[8px] text-slate-500">Sharpe</span>
									<span class="font-bold {Number(cExp.sharpe_ratio) === bestSharpe ? 'text-emerald-300 underline' : 'text-sky-400'}">{Number(cExp.sharpe_ratio ?? 0).toFixed(2)}</span>
								</div>
								<div>
									<span class="block font-sans text-[8px] text-slate-500">Sortino</span>
									<span class="font-bold {Number(cExp.sortino_ratio) === bestSortino ? 'text-emerald-300 underline' : 'text-cyan-400'}">{Number(cExp.sortino_ratio ?? 0).toFixed(2)}</span>
								</div>
								<div>
									<span class="block font-sans text-[8px] text-slate-500">CAGR</span>
									<span class="font-bold text-emerald-400">{Number(cExp.cagr ?? 0).toFixed(1)}%</span>
								</div>
								<div>
									<span class="block font-sans text-[8px] text-slate-500">MaxDD</span>
									<span class="font-bold {Number(cExp.max_drawdown_pct) === bestDd ? 'text-emerald-300 underline' : 'text-rose-400'}">{Number(cExp.max_drawdown_pct ?? 0).toFixed(1)}%</span>
								</div>
								<div>
									<span class="block font-sans text-[8px] text-slate-500">Win</span>
									<span class="font-bold text-amber-400">{((cExp.win_rate > 1 ? cExp.win_rate : (cExp.win_rate ?? 0) * 100)).toFixed(0)}%</span>
								</div>
							</div>
							{#if isRegBusy && !reg}
								<div class="text-[10px] text-cyan-400 flex items-center gap-1.5">
									<RefreshCw class="h-3 w-3 animate-spin" />
									<span>Lade Regime-Daten...</span>
								</div>
							{:else if reg}
								<div class="grid grid-cols-3 gap-1 font-mono text-[9px] text-slate-300">
									<div class="rounded bg-slate-900 p-1 border border-slate-800/80">
										<span class="block text-slate-500">VIX &lt; 15</span>
										<span>{reg.vix_regime_breakdown?.vix_lt_15 ? `${reg.vix_regime_breakdown.vix_lt_15.strategy_return_pct}% (SR ${reg.vix_regime_breakdown.vix_lt_15.strategy_sharpe})` : '-'}</span>
									</div>
									<div class="rounded bg-slate-900 p-1 border border-slate-800/80">
										<span class="block text-slate-500">VIX ≥ 25</span>
										<span class="text-rose-300">{reg.vix_regime_breakdown?.vix_gte_25 ? `${reg.vix_regime_breakdown.vix_gte_25.strategy_return_pct}% (DD ${reg.vix_regime_breakdown.vix_gte_25.strategy_max_drawdown_pct ?? 0}%)` : '-'}</span>
									</div>
									<div class="rounded bg-slate-900 p-1 border border-slate-800/80">
										<span class="block text-slate-500">&lt; SMA200</span>
										<span>{reg.trend_regime_breakdown?.below_sma200 ? `${reg.trend_regime_breakdown.below_sma200.strategy_return_pct}% (DD ${reg.trend_regime_breakdown.below_sma200.strategy_max_drawdown_pct ?? 0}%)` : '-'}</span>
									</div>
								</div>
							{/if}
						</div>
					{/each}
				</div>

				<!-- Desktop Compact Comparison Matrix (>= md) -->
				<div class="hidden md:block overflow-x-auto rounded-lg border border-slate-800 bg-slate-950/90">
					<table class="w-full text-left text-[11px] font-mono">
						<thead class="bg-slate-900/90 text-[10px] uppercase text-slate-400 border-b border-slate-800 font-sans">
							<tr>
								<th class="p-2">Run</th>
								<th class="p-2">Parameter-DNA</th>
								<th class="p-2">Sharpe</th>
								<th class="p-2">Sortino</th>
								<th class="p-2">CAGR</th>
								<th class="p-2">Max DD</th>
								<th class="p-2">Win</th>
								<th class="p-2">Worst Shock</th>
								<th class="p-2">VIX &lt; 15</th>
								<th class="p-2">VIX ≥ 25</th>
								<th class="p-2">&lt; SMA200</th>
							</tr>
						</thead>
						<tbody class="divide-y divide-slate-800/80">
							{#each selectedCompareRuns as cExp}
								{@const cPills = getCoreParamPills(cExp)}
								{@const wShock = getWorstShock(cExp)}
								{@const reg = cExp.regime_summary}
								{@const isRegBusy = cExp.run_id ? regimeLoadingMap[Number(cExp.run_id)] : false}
								<tr class="hover:bg-slate-900/60">
									<td class="p-2 font-bold text-slate-100 whitespace-nowrap">
										#{cExp.run_id}
										<span class="block font-sans text-[9px] font-normal text-slate-400">{cExp.strategy_label || cExp.strategy_type}</span>
									</td>
									<td class="p-2 font-sans">
										<div class="flex flex-wrap gap-1 font-mono text-[9px]">
											{#each cPills as p}
												<span class="rounded border px-1 py-0.5 {p.cls}">{p.label}</span>
											{/each}
										</div>
									</td>
									<td class="p-2 font-bold {Number(cExp.sharpe_ratio) === bestSharpe ? 'text-emerald-300 underline' : 'text-sky-400'}">
										{Number(cExp.sharpe_ratio ?? 0).toFixed(2)}
									</td>
									<td class="p-2 font-bold {Number(cExp.sortino_ratio) === bestSortino ? 'text-emerald-300 underline' : 'text-cyan-400'}">
										{Number(cExp.sortino_ratio ?? 0).toFixed(2)}
									</td>
									<td class="p-2 text-emerald-400">{Number(cExp.cagr ?? 0).toFixed(1)}%</td>
									<td class="p-2 {Number(cExp.max_drawdown_pct) === bestDd ? 'text-emerald-300 underline font-bold' : 'text-rose-400'}">
										{Number(cExp.max_drawdown_pct ?? 0).toFixed(1)}%
									</td>
									<td class="p-2 text-amber-400">{((cExp.win_rate > 1 ? cExp.win_rate : (cExp.win_rate ?? 0) * 100)).toFixed(0)}%</td>
									<td class="p-2 whitespace-nowrap">
										{#if wShock}
											<span class="text-rose-400 font-bold">{wShock.dd.toFixed(1)}%</span>
											<span class="block text-[9px] font-sans text-slate-500 truncate max-w-[110px]" title={wShock.name}>{wShock.name}</span>
										{:else}
											<span class="text-slate-600">-</span>
										{/if}
									</td>
									<td class="p-2 whitespace-nowrap">
										{#if isRegBusy && !reg}
											<RefreshCw class="h-3 w-3 animate-spin text-cyan-400" />
										{:else if reg?.vix_regime_breakdown?.vix_lt_15}
											{@const v15 = reg.vix_regime_breakdown.vix_lt_15}
											<span class="{v15.strategy_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}">{v15.strategy_return_pct >= 0 ? '+' : ''}{v15.strategy_return_pct}%</span>
											<span class="block text-[9px] text-slate-400">SR {v15.strategy_sharpe} &bull; {v15.strategy_time_in_market_pct}%</span>
										{:else}
											<span class="text-slate-600">-</span>
										{/if}
									</td>
									<td class="p-2 whitespace-nowrap">
										{#if isRegBusy && !reg}
											<RefreshCw class="h-3 w-3 animate-spin text-cyan-400" />
										{:else if reg?.vix_regime_breakdown?.vix_gte_25}
											{@const v25 = reg.vix_regime_breakdown.vix_gte_25}
											<span class="{v25.strategy_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}">{v25.strategy_return_pct >= 0 ? '+' : ''}{v25.strategy_return_pct}%</span>
											<span class="block text-[9px] text-rose-400/80">DD {v25.strategy_max_drawdown_pct ?? 0}%</span>
										{:else}
											<span class="text-slate-600">-</span>
										{/if}
									</td>
									<td class="p-2 whitespace-nowrap">
										{#if isRegBusy && !reg}
											<RefreshCw class="h-3 w-3 animate-spin text-cyan-400" />
										{:else if reg?.trend_regime_breakdown?.below_sma200}
											{@const b200 = reg.trend_regime_breakdown.below_sma200}
											<span class="{b200.strategy_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}">{b200.strategy_return_pct >= 0 ? '+' : ''}{b200.strategy_return_pct}%</span>
											<span class="block text-[9px] text-slate-400">DD {b200.strategy_max_drawdown_pct ?? 0}%</span>
										{:else}
											<span class="text-slate-600">-</span>
										{/if}
									</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			{/if}
		</div>
	{/if}

	<!-- Mobile Card View (< md) -->
	<div class="md:hidden space-y-3">
		{#each topExperiments as exp}
			{@const expKey = exp.run_id ?? exp.id ?? exp.hypothesis_id}
			{@const isExpanded = expandedExpId === expKey}
			{@const pills = getCoreParamPills(exp)}
			{@const periodStart = exp.start_date || exp.config?.start_date}
			{@const periodEnd = exp.end_date || exp.config?.end_date}
			{@const isChecked = exp.run_id ? selectedCompareRunIds.includes(Number(exp.run_id)) : false}
			<div class="rounded-xl border {isChecked ? 'border-emerald-500/60 bg-slate-900' : 'border-slate-800 bg-slate-900/85'} p-3.5 shadow-lg space-y-3">
				<!-- Top Badges -->
				<div class="flex flex-wrap items-center justify-between gap-2">
					<div class="flex flex-wrap items-center gap-1.5">
						{#if exp.run_id}
							<label class="inline-flex items-center gap-1 cursor-pointer rounded bg-slate-950/90 border border-slate-700 px-1.5 py-0.5 font-mono text-[10px] font-bold text-slate-200">
								<input
									type="checkbox"
									checked={isChecked}
									onchange={() => toggleCompareRun(exp.run_id)}
									class="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 text-emerald-500 focus:ring-0"
									title="Für Vergleich auswählen"
								/>
								<span>Run #{exp.run_id}</span>
							</label>
						{/if}
						{#if exp.source === 'EXTERNAL' || exp.session_id?.startsWith('ext_')}
							<span class="inline-flex items-center gap-1 rounded bg-emerald-500/20 px-2 py-0.5 text-[10px] font-bold text-emerald-300 border border-emerald-500/30">
								<Bot class="h-2.5 w-2.5 text-emerald-400" />
								<span>Agent</span>
							</span>
							{#if exp.is_best_in_session}
								<span class="inline-flex items-center gap-1 text-[10px] font-bold text-amber-400">
									<Trophy class="h-2.5 w-2.5" />
									<span>Bester</span>
								</span>
							{/if}
						{:else if exp.source === 'LAB' || (exp.session_id && exp.session_id !== 'studio_manual')}
							<span class="inline-flex items-center gap-1 rounded bg-purple-500/20 px-2 py-0.5 text-[10px] font-bold text-purple-300 border border-purple-500/30">
								<Sparkles class="h-2.5 w-2.5 text-purple-400" />
								<span>Labor Gen {exp.generation}</span>
							</span>
							{#if exp.is_best_in_session}
								<span class="inline-flex items-center gap-1 text-[10px] font-bold text-amber-400">
									<Trophy class="h-2.5 w-2.5" />
									<span>Bester</span>
								</span>
							{/if}
						{:else}
							<span class="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 text-[10px] font-semibold text-slate-300 border border-slate-700">
								<Sliders class="h-2.5 w-2.5 text-slate-400" />
								<span>Studio</span>
							</span>
						{/if}
						<button
							type="button"
							onclick={() => { leaderboardStrategy = exp.strategy_type || 'custom'; loadTopExperiments(); }}
							class="rounded bg-sky-500/10 border border-sky-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-sky-300"
						>
							{exp.strategy_label || exp.strategy_type || 'Custom'}
						</button>
						<span class="rounded bg-indigo-500/15 border border-indigo-500/30 px-1.5 py-0.5 font-mono text-[10px] font-bold text-indigo-300">
							{exp.config?.symbol || inferSymbolFromConfig(exp.config)}
						</span>
						{#if exp.shock_results && exp.shock_results.length > 0}
							<span class="inline-flex items-center gap-0.5 rounded bg-amber-500/10 border border-amber-500/30 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
								<Flame class="h-2.5 w-2.5" />
								{exp.shock_results.length} Shocks
							</span>
						{/if}
						{#if exp.kb_hypothesis_id}
							<button
								type="button"
								onclick={() => onOpenKnowledgeEntry(exp.kb_hypothesis_id)}
								class="rounded bg-emerald-500/10 border border-emerald-500/30 px-1.5 py-0.5 text-[10px] font-bold text-emerald-300"
							>
								Wiki: {exp.kb_hypothesis_id}
							</button>
						{/if}
					</div>
				</div>

				<!-- Title & Rationale -->
				<div>
					<div class="text-xs font-semibold text-slate-100 leading-snug">{exp.hypothesis_text}</div>
					{#if exp.session_goal && exp.session_id !== 'studio_manual'}
						<div class="text-[10px] text-slate-400 italic mt-0.5">Ziel: "{exp.session_goal}"</div>
					{:else if exp.economic_rationale}
						<div class="text-[10px] text-slate-400 italic mt-0.5">{exp.economic_rationale}</div>
					{/if}
					{#if pills.length > 0}
						<div class="mt-2 flex flex-wrap items-center gap-1 font-mono text-[10px]">
							{#each pills as pill}
								<span class="rounded border px-1.5 py-0.5 font-semibold {pill.cls}">
									{pill.label}
								</span>
							{/each}
						</div>
					{/if}
				</div>

				<!-- 5-Column KPI Grid -->
				<div class="grid grid-cols-5 gap-1 rounded-lg border border-slate-800/90 bg-slate-950/70 p-2 text-center font-mono text-[11px]">
					<div>
						<span class="block font-sans text-[9px] uppercase text-slate-500">Sharpe</span>
						<span class="font-bold text-sky-400">{exp.sharpe_ratio?.toFixed(2)}</span>
					</div>
					<div>
						<span class="block font-sans text-[9px] uppercase text-slate-500">Sortino</span>
						<span class="font-bold text-cyan-400">{Number(exp.sortino_ratio ?? 0).toFixed(2)}</span>
					</div>
					<div>
						<span class="block font-sans text-[9px] uppercase text-slate-500">CAGR</span>
						<span class="font-bold text-emerald-400">{exp.cagr?.toFixed(1)}%</span>
					</div>
					<div>
						<span class="block font-sans text-[9px] uppercase text-slate-500">MaxDD</span>
						<span class="font-bold text-rose-400">{exp.max_drawdown_pct?.toFixed(1)}%</span>
					</div>
					<div>
						<span class="block font-sans text-[9px] uppercase text-slate-500">Win</span>
						<span class="font-bold text-amber-400">{((exp.win_rate !== undefined && exp.win_rate !== null ? (exp.win_rate > 1 ? exp.win_rate : exp.win_rate * 100) : 0)).toFixed(0)}%</span>
					</div>
				</div>

				<!-- Footer: Meta & Actions -->
				<div class="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-slate-800/80">
					<div class="flex items-center gap-3 font-mono text-[10px] text-slate-400">
						<span>Trades: <strong class="text-slate-200">{exp.total_trades ?? '-'}</strong></span>
						{#if periodStart && periodEnd}
							<div class="flex flex-col leading-tight">
								<span>{periodStart}</span>
								<span class="text-slate-500">&rarr; {periodEnd}</span>
							</div>
						{/if}
					</div>

					<div class="flex items-center gap-1.5 ml-auto">
						<button
							type="button"
							onclick={() => onAddAsSubStrategy(exp)}
							title="Diesen Run als zusätzliche Sub-Strategie ins Studio hinzufügen"
							class="rounded-lg border border-purple-500/40 bg-purple-600/20 px-2 py-1.5 text-[11px] font-semibold text-purple-300 hover:bg-purple-600 hover:text-white transition"
						>
							+ Sub
						</button>
						<button
							type="button"
							onclick={() => onLoadInStudio(exp)}
							class="rounded-lg bg-sky-600/30 px-2.5 py-1.5 text-[11px] font-semibold text-sky-300 hover:bg-sky-600 hover:text-white transition"
						>
							Im Studio öffnen
						</button>
						<button
							type="button"
							onclick={() => toggleExpandRow(expKey, exp.hypothesis_id, exp.run_id)}
							class="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-[11px] font-medium text-slate-300 hover:bg-slate-700 hover:text-white transition"
						>
							{isExpanded ? 'Schließen' : 'Details'}
						</button>
					</div>
				</div>

				{#if isExpanded}
					<div class="pt-1">
						{@render experimentDetailsDrawer(exp, expKey)}
					</div>
				{/if}
			</div>
		{/each}

		{#if isLeaderboardLoading && topExperiments.length === 0}
			<div class="space-y-3">
				{#each [1, 2, 3] as _}
					<div class="rounded-xl border border-slate-800 bg-slate-900/60 p-4 animate-pulse space-y-2.5">
						<div class="flex gap-2">
							<div class="h-4 w-20 rounded bg-slate-800"></div>
							<div class="h-4 w-24 rounded bg-slate-800"></div>
						</div>
						<div class="h-3.5 w-3/4 rounded bg-slate-800"></div>
						<div class="h-10 w-full rounded-lg bg-slate-800/70"></div>
					</div>
				{/each}
			</div>
		{:else if topExperiments.length === 0}
			<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-8 text-center text-slate-500 italic text-xs">
				Keine Experimente für diesen Filter gefunden. Starte einen Lauf im Studio oder führe eine Forschung im Labor durch!
			</div>
		{/if}
	</div>

	<!-- Desktop Table View (>= md) -->
	<div class="hidden md:block overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-xl">
		<table class="w-full text-left text-xs">
			<thead class="sticky top-0 bg-slate-900 text-[10px] uppercase text-slate-400 border-b border-slate-800">
				<tr>
					<th class="p-2.5 w-8 text-center" title="Für Vergleich auswählen">
						<Scale class="h-3.5 w-3.5 text-slate-500 mx-auto" />
					</th>
					<th class="p-2.5 w-8"></th>
					<th class="p-2.5">Quelle & Strategie</th>
					<th class="p-2.5">Run / Setup & Parameter-DNA</th>
					<th class="p-2.5">Sharpe</th>
					<th class="p-2.5">Sortino</th>
					<th class="p-2.5">CAGR</th>
					<th class="p-2.5">Max DD</th>
					<th class="p-2.5">Win Rate</th>
					<th class="p-2.5">Trades</th>
					<th class="p-2.5">Test-Zeitraum</th>
					<th class="p-2.5 text-right">Aktion</th>
				</tr>
			</thead>
			<tbody class="divide-y divide-slate-800 font-mono text-[11px]">
				{#each topExperiments as exp}
					{@const expKey = exp.run_id ?? exp.id ?? exp.hypothesis_id}
					{@const isExpanded = expandedExpId === expKey}
					{@const isChecked = exp.run_id ? selectedCompareRunIds.includes(Number(exp.run_id)) : false}
					{@const pills = getCoreParamPills(exp)}
					{@const periodStart = exp.start_date || exp.config?.start_date}
					{@const periodEnd = exp.end_date || exp.config?.end_date}
					<tr class="hover:bg-slate-800/40 transition-colors {isChecked ? 'bg-emerald-950/20' : isExpanded ? 'bg-slate-800/30' : ''}">
						<!-- Compare Checkbox -->
						<td class="p-2 text-center w-8">
							{#if exp.run_id}
								<input
									type="checkbox"
									checked={isChecked}
									onchange={() => toggleCompareRun(exp.run_id)}
									class="h-3.5 w-3.5 cursor-pointer rounded border-slate-600 bg-slate-950 text-emerald-500 focus:ring-0"
									title="Run #{exp.run_id} für Vergleich auswählen"
								/>
							{/if}
						</td>

						<!-- Expand / Collapse Toggle -->
						<td class="p-2 text-center w-8">
							<button
								type="button"
								onclick={() => toggleExpandRow(expKey, exp.hypothesis_id, exp.run_id)}
								class="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white transition"
								title={isExpanded ? 'Details zuklappen' : 'Parameter & Details aufklappen'}
							>
								{#if isExpanded}
									<ChevronUp class="h-3.5 w-3.5 text-sky-400" />
								{:else}
									<ChevronDown class="h-3.5 w-3.5 text-slate-400" />
								{/if}
							</button>
						</td>

						<!-- Source & Archetype -->
						<td class="p-2.5 font-sans whitespace-nowrap">
							<div class="flex flex-col gap-1 items-start">
								{#if exp.run_id}
							<span class="rounded bg-slate-950/90 border border-slate-700 px-1.5 py-0.5 font-mono text-[10px] font-bold text-slate-200">
								Run #{exp.run_id}
							</span>
						{/if}
						{#if exp.source === 'EXTERNAL' || exp.session_id?.startsWith('ext_')}
									<div class="flex items-center gap-1.5">
										<span class="inline-flex items-center gap-1 rounded bg-emerald-500/20 px-2 py-0.5 text-[10px] font-bold text-emerald-300 border border-emerald-500/30">
											<Bot class="h-2.5 w-2.5 text-emerald-400" />
											<span>Agent</span>
										</span>
										{#if exp.is_best_in_session}
											<span class="inline-flex items-center gap-1 text-[9px] font-bold text-amber-400">
												<Trophy class="h-2.5 w-2.5" />
												<span>Bester Run</span>
											</span>
										{/if}
									</div>
								{:else if exp.source === 'LAB' || (exp.session_id && exp.session_id !== 'studio_manual')}
									<div class="flex items-center gap-1.5">
										<span class="inline-flex items-center gap-1 rounded bg-purple-500/20 px-2 py-0.5 text-[10px] font-bold text-purple-300 border border-purple-500/30">
											<Sparkles class="h-2.5 w-2.5 text-purple-400" />
											<span>Labor Gen {exp.generation}</span>
										</span>
										{#if exp.is_best_in_session}
											<span class="inline-flex items-center gap-1 text-[9px] font-bold text-amber-400">
												<Trophy class="h-2.5 w-2.5" />
												<span>Bester Run</span>
											</span>
										{/if}
									</div>
								{:else}
									<span class="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 text-[10px] font-semibold text-slate-300 border border-slate-700">
										<Sliders class="h-2.5 w-2.5 text-slate-400" />
										<span>Studio</span>
									</span>
								{/if}
								<div class="flex flex-wrap items-center gap-1">
									<button
										type="button"
										onclick={() => { leaderboardStrategy = exp.strategy_type || 'custom'; loadTopExperiments(); }}
										title="Nach dieser Strategie filtern"
										class="rounded bg-sky-500/10 border border-sky-500/30 px-1.5 py-0.5 text-[9px] font-semibold text-sky-300 hover:bg-sky-500/20 transition"
									>
										{exp.strategy_label || exp.strategy_type || 'Custom'}
									</button>
									<span class="rounded bg-indigo-500/15 border border-indigo-500/30 px-1.5 py-0.5 font-mono text-[9px] font-bold text-indigo-300">
										{exp.config?.symbol || inferSymbolFromConfig(exp.config)}
									</span>
									{#if exp.shock_results && exp.shock_results.length > 0}
										<span title={`${exp.shock_results.length} Shock Stress-Tests vorhanden`} class="inline-flex items-center gap-0.5 rounded bg-amber-500/10 border border-amber-500/30 px-1.5 py-0.5 text-[9px] font-medium text-amber-300">
											<Flame class="h-2.5 w-2.5" />
											{exp.shock_results.length}
										</span>
									{/if}
									{#if exp.kb_hypothesis_id}
										<button
											type="button"
											onclick={() => onOpenKnowledgeEntry(exp.kb_hypothesis_id)}
											title="Zugehörige Hypothesen-Akte im Strategie-Wiki öffnen"
											class="rounded bg-emerald-500/10 border border-emerald-500/30 px-1.5 py-0.5 text-[9px] font-bold text-emerald-300 hover:bg-emerald-500/20 transition"
										>
											Wiki: {exp.kb_hypothesis_id}
										</button>
									{/if}
								</div>
							</div>
						</td>

						<!-- Hypothesis & Core Parameter DNA -->
						<td class="p-2.5 font-sans min-w-[240px]">
							<div class="font-medium text-slate-200">{exp.hypothesis_text}</div>
							{#if exp.session_goal && exp.session_id !== 'studio_manual'}
								<div class="text-[10px] text-slate-400 italic">Ziel: "{exp.session_goal}"</div>
							{:else if exp.economic_rationale}
								<div class="text-[10px] text-slate-400 italic">{exp.economic_rationale}</div>
							{/if}

							<!-- Core-4 Parameter DNA Badges -->
							{#if pills.length > 0}
								<div class="mt-1.5 flex flex-wrap items-center gap-1 font-mono text-[10px]">
									{#each pills as pill}
										<span class="rounded border px-1.5 py-0.5 font-semibold {pill.cls}">
											{pill.label}
										</span>
									{/each}
								</div>
							{/if}
						</td>

						<!-- Metrics -->
						<td class="p-2.5 font-bold text-sky-400">{exp.sharpe_ratio?.toFixed(2)}</td>
						<td class="p-2.5 font-bold text-cyan-400">{Number(exp.sortino_ratio ?? 0).toFixed(2)}</td>
						<td class="p-2.5 text-emerald-400">{exp.cagr?.toFixed(1)}%</td>
						<td class="p-2.5 text-rose-400">{exp.max_drawdown_pct?.toFixed(1)}%</td>
						<td class="p-2.5 text-amber-400">{((exp.win_rate !== undefined && exp.win_rate !== null ? (exp.win_rate > 1 ? exp.win_rate : exp.win_rate * 100) : 0)).toFixed(0)}%</td>
						<td class="p-2.5 text-slate-300">{exp.total_trades ?? '-'}</td>

						<!-- Test Period (Start to End, two-line) -->
						<td class="p-2.5 font-mono text-[10px] whitespace-nowrap text-slate-300">
							{#if periodStart && periodEnd}
								<div class="flex flex-col leading-tight">
									<span>{periodStart}</span>
									<span class="text-slate-400">&rarr; {periodEnd}</span>
								</div>
							{:else}
								<span class="text-slate-500 italic">-</span>
							{/if}
						</td>

						<!-- Actions -->
						<td class="p-2.5 text-right whitespace-nowrap">
							<div class="flex items-center justify-end gap-1.5">
								<button
									type="button"
									onclick={() => onAddAsSubStrategy(exp)}
									title="Diesen Run als zusätzliche Sub-Strategie ins Studio hinzufügen"
									class="rounded border border-purple-500/40 bg-purple-600/20 px-2 py-1 text-[11px] font-semibold text-purple-300 hover:bg-purple-600 hover:text-white transition font-sans"
								>
									+ Sub
								</button>
								<button
									onclick={() => onLoadInStudio(exp)}
									class="rounded bg-sky-600/30 px-2.5 py-1 text-[11px] font-semibold text-sky-400 hover:bg-sky-600 hover:text-white transition font-sans"
								>
									Im Studio öffnen
								</button>
								<button
									type="button"
									onclick={() => toggleExpandRow(expKey, exp.hypothesis_id, exp.run_id)}
									class="rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] font-medium text-slate-300 hover:bg-slate-700 hover:text-white transition font-sans"
								>
									{isExpanded ? 'Schließen' : 'Details'}
								</button>
							</div>
						</td>
					</tr>

					<!-- Expandable Detailed Configuration Drawer -->
					{#if isExpanded}
						<tr class="bg-slate-950/70 border-b border-slate-800">
							<td colspan="12" class="p-4 font-sans">
								{@render experimentDetailsDrawer(exp, expKey)}
							</td>
						</tr>
					{/if}
				{/each}
				{#if isLeaderboardLoading && topExperiments.length === 0}
					<tr>
						<td colspan="12" class="p-8 text-center text-slate-400 font-sans text-xs">
							<span class="inline-flex items-center gap-2">
								<RefreshCw class="h-3.5 w-3.5 animate-spin text-sky-400" />
								<span>Lade Leaderboard-Experimente...</span>
							</span>
						</td>
					</tr>
				{:else if topExperiments.length === 0}
					<tr>
						<td colspan="12" class="p-8 text-center text-slate-500 italic font-sans text-xs">
							Keine Experimente für diesen Filter gefunden. Starte einen Lauf im Studio oder führe eine Forschung im Labor durch!
						</td>
					</tr>
				{/if}
			</tbody>
		</table>
	</div>

	<!-- Responsive Leaderboard Chat Drawer (Desktop Side Drawer / Mobile Full Sheet) -->
	{#if isLeaderboardChatOpen}
		<div class="fixed inset-0 md:inset-auto md:top-16 md:right-4 md:bottom-4 z-50 md:w-[420px] flex flex-col bg-slate-950 md:rounded-2xl border-0 md:border border-slate-700/90 shadow-2xl overflow-hidden">
			<!-- Chat Header -->
			<div class="flex items-center justify-between gap-2 border-b border-slate-800 bg-slate-900 px-4 py-3">
				<div class="min-w-0">
					<div class="flex items-center gap-2">
						<Bot class="h-4 w-4 text-sky-400 shrink-0" />
						<span class="text-xs font-bold text-white truncate">Leaderboard-Assistent</span>
					</div>
					<div class="mt-1 flex flex-wrap items-center gap-1.5">
						{#if selectedCompareRuns.length >= 2}
							<span class="inline-flex items-center gap-1 rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
								Fokus: {selectedCompareRuns.map((r) => '#' + r.run_id).join(' vs. ')}
							</span>
						{:else}
							<span class="inline-flex items-center gap-1 rounded bg-sky-500/15 border border-sky-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-sky-300">
								Kontext: Aktuelle Filter ({topExperiments.length} Runs)
							</span>
						{/if}
					</div>
				</div>
				<div class="flex items-center gap-1.5 shrink-0">
					{#if leaderboardChatMessages.length > 0}
						<button
							type="button"
							onclick={() => (leaderboardChatMessages = [])}
							class="rounded-lg border border-slate-700 bg-slate-800 px-2 py-1 text-[10px] text-slate-300 hover:text-white transition"
						>
							Leeren
						</button>
					{/if}
					<button
						type="button"
						onclick={() => (isLeaderboardChatOpen = false)}
						class="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white transition"
						title="Chat schließen"
					>
						<X class="h-4 w-4" />
					</button>
				</div>
			</div>

			<!-- Chat Messages -->
			<div
				bind:this={leaderboardChatScrollArea}
				class="flex-1 overflow-y-auto p-3.5 space-y-3 text-xs"
			>
				{#if leaderboardChatMessages.length === 0}
					<div class="rounded-xl border border-slate-800 bg-slate-900/70 p-3 space-y-2.5 text-slate-300">
						<p class="leading-relaxed">
							{#if selectedCompareRuns.length >= 2}
								Ich analysiere gezielt deine <strong>{selectedCompareRuns.length} markierten Runs</strong> ({selectedCompareRuns.map((r) => '#' + r.run_id).join(', ')}) inkl. Sortino, Shock-Tests und Regime-Daten.
							{:else}
								Ich sehe deine <strong>aktuell gefilterten {topExperiments.length} Runs</strong> im Leaderboard. Markiere 2+ Runs per Checkbox für einen direkten Vergleich oder stelle mir Fragen zur aktuellen Auswahl.
							{/if}
						</p>
						<div class="flex flex-wrap gap-1.5 pt-1">
							{#if selectedCompareRuns.length >= 2}
								<button
									type="button"
									onclick={() => sendLeaderboardChat('Vergleiche die markierten Runs hinsichtlich Sortino, Tail-Risiko in Shock-Tests und Regime-Stabilität.')}
									class="rounded-lg border border-slate-700 bg-slate-800/90 px-2.5 py-1.5 text-[11px] text-sky-300 hover:bg-slate-800 text-left transition"
								>
									Tail-Risiko &amp; Sortino vergleichen
								</button>
								<button
									type="button"
									onclick={() => sendLeaderboardChat('Wie haben die markierten Runs im Bärenmarkt (close < sma(200)) performt?')}
									class="rounded-lg border border-slate-700 bg-slate-800/90 px-2.5 py-1.5 text-[11px] text-cyan-300 hover:bg-slate-800 text-left transition"
								>
									Bei close &lt; sma(200) prüfen
								</button>
							{:else}
								<button
									type="button"
									onclick={() => sendLeaderboardChat('Welcher der aktuell gefilterten Runs bietet das beste Verhältnis aus Sortino, Sharpe und Crash-Resilienz?')}
									class="rounded-lg border border-slate-700 bg-slate-800/90 px-2.5 py-1.5 text-[11px] text-sky-300 hover:bg-slate-800 text-left transition"
								>
									Bester Run nach Risiko-Profil?
								</button>
								<button
									type="button"
									onclick={() => sendLeaderboardChat('Welche Parameter-Muster fallen bei den Top-Runs in diesem Filter auf?')}
									class="rounded-lg border border-slate-700 bg-slate-800/90 px-2.5 py-1.5 text-[11px] text-emerald-300 hover:bg-slate-800 text-left transition"
								>
									Parameter-Muster erkennen
								</button>
							{/if}
						</div>
					</div>
				{:else}
					{#each leaderboardChatMessages as msg}
						<div class="flex {msg.role === 'user' ? 'justify-end' : 'justify-start'}">
							<div class="max-w-[90%] rounded-xl px-3 py-2 {msg.role === 'user' ? 'bg-sky-600 text-white' : 'bg-slate-900 border border-slate-800 text-slate-200'}">
								{#if msg.role === 'assistant'}
									<div class="prose prose-invert prose-xs max-w-none whitespace-pre-wrap leading-relaxed">{msg.text}</div>
								{:else}
									<div class="whitespace-pre-wrap">{msg.text}</div>
								{/if}
							</div>
						</div>
					{/each}
					{#if isLeaderboardChatLoading}
						<div class="flex justify-start">
							<div class="rounded-xl border border-slate-800 bg-slate-900 px-3 py-2 text-slate-400 flex items-center gap-2">
								<RefreshCw class="h-3.5 w-3.5 animate-spin text-sky-400" />
								<span>Analysiere Runs &amp; Regimes...</span>
							</div>
						</div>
					{/if}
				{/if}
			</div>

			<!-- Chat Input -->
			<form
				onsubmit={(e) => { e.preventDefault(); sendLeaderboardChat(); }}
				class="border-t border-slate-800 bg-slate-900 p-3 flex items-center gap-2"
			>
				<input
					type="text"
					bind:value={leaderboardChatInput}
					placeholder={selectedCompareRuns.length >= 2 ? 'Frage zu den markierten Runs (z. B. vix < 12)...' : 'Frage zur aktuellen Filterauswahl...'}
					class="flex-1 min-w-0 rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
				/>
				<button
					type="submit"
					disabled={isLeaderboardChatLoading || !leaderboardChatInput.trim()}
					class="rounded-xl bg-sky-600 p-2 text-white hover:bg-sky-500 disabled:opacity-40 transition shrink-0"
					title="Senden"
				>
					<Send class="h-4 w-4" />
				</button>
			</form>
		</div>
	{/if}
</div>
