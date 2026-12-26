<script lang="ts">
	import {
		Bookmark,
		Filter,
		ChevronUp,
		ChevronDown,
		Plus,
		RefreshCw,
		Sliders,
		Save,
		X,
		Trash2,
		CircleAlert
	} from '@lucide/svelte';
	import {
		DEFAULT_KB_STRATEGIES,
		formatDomainLabel,
		parseCsvList,
		parseLineList,
		parseIntList
	} from '#lib/utils/formatters.ts';

	let {
		initialEntryId = null,
		onEntryHandled
	}: {
		initialEntryId?: string | null;
		onEntryHandled?: () => void;
	} = $props();

	let kbEntries = $state<any[]>([]);
	let isKbLoading = $state(false);
	let mobileKbFiltersOpen = $state(false);
	let kbStrategies = $state<{ slug: string; label: string }[]>([...DEFAULT_KB_STRATEGIES]);
	let kbDomains = $state<{ slug: string; label: string }[]>([
		{ slug: '00_strategy_general', label: '00 Strategy General & Playbooks' },
		{ slug: '01_setup_and_legs', label: '01 Setup & Legs' },
		{ slug: '02_entry_and_filters', label: '02 Entry & Filters' },
		{ slug: '03_exit_and_rolling', label: '03 Exit & Rolling' },
		{ slug: '04_sizing_and_risk', label: '04 Sizing & Risk' },
		{ slug: '05_regime_and_stress', label: '05 Regime & Stress' },
		{ slug: '06_custom_policy', label: '06 Custom Policy' },
		{ slug: '07_multi_factor', label: '07 Multi-Factor' }
	]);
	let kbSelectedStrategy = $state('all');
	let kbSelectedDomain = $state('all');
	let kbSelectedCategory = $state('all');
	let kbSelectedBucket = $state('all');
	let kbSearchQuery = $state('');
	let activeKbFilterCount = $derived(
		(kbSearchQuery.trim() ? 1 : 0) +
			(kbSelectedStrategy !== 'all' ? 1 : 0) +
			(kbSelectedCategory !== 'all' ? 1 : 0) +
			(kbSelectedBucket !== 'all' ? 1 : 0) +
			(kbSelectedDomain !== 'all' ? 1 : 0)
	);
	let kbSelectedEntry = $state<any | null>(null);
	let kbDomainIndexMd = $state('');
	let kbShowRawIndex = $state(false);
	let kbIsEditing = $state(false);
	let kbCreateCategory = $state<'hypotheses' | 'insights' | null>(null);
	let kbEditSaving = $state(false);
	let kbEditDeleting = $state(false);
	let kbActionError = $state('');
	let kbEditForm = $state({
		title: '',
		strategy: 'naked_put',
		primary_domain: '00_strategy_general',
		secondary_domains: '',
		related_strategies: '',
		tested_scope: '',
		key_finding: '',
		failure_reason: '',
		supporting_runs: '',
		contradicting_runs: '',
		untested_blindspots: '',
		open_questions: '',
		derived_from: '',
		insight_type: 'RULE',
		supporting_runs_count: 0,
		boundary_conditions: '',
		body: ''
	});

	function selectKnowledgeEntry(entry: any) {
		kbSelectedEntry = entry;
		kbIsEditing = false;
		kbCreateCategory = null;
		kbActionError = '';
	}

	function startCreateKnowledgeEntry(category: 'hypotheses' | 'insights' = 'hypotheses') {
		kbShowRawIndex = false;
		kbActionError = '';
		kbCreateCategory = category;
		kbIsEditing = true;
		const defaultStrategy =
			kbSelectedStrategy !== 'all'
				? kbSelectedStrategy
				: (kbStrategies.find((s) => s.slug === 'naked_put')?.slug || kbStrategies[0]?.slug || 'naked_put');
		const defaultDomain =
			kbSelectedDomain !== 'all'
				? kbSelectedDomain
				: (kbDomains.find((d) => d.slug === '00_strategy_general')?.slug || kbDomains[0]?.slug || '00_strategy_general');
		kbEditForm = {
			title: '',
			strategy: defaultStrategy,
			primary_domain: defaultDomain,
			secondary_domains: '',
			related_strategies: '',
			tested_scope: '',
			key_finding: '',
			failure_reason: '',
			supporting_runs: '',
			contradicting_runs: '',
			untested_blindspots: '',
			open_questions: '',
			derived_from: '',
			insight_type: 'RULE',
			supporting_runs_count: 0,
			boundary_conditions: '',
			body: ''
		};
	}

	function startEditKnowledgeEntry() {
		if (!kbSelectedEntry) return;
		kbShowRawIndex = false;
		kbActionError = '';
		kbCreateCategory = null;
		kbEditForm = {
			title: kbSelectedEntry.title || '',
			strategy: kbSelectedEntry.strategy || 'naked_put',
			primary_domain: kbSelectedEntry.primary_domain || '00_strategy_general',
			secondary_domains: (kbSelectedEntry.secondary_domains || []).join(', '),
			related_strategies: (kbSelectedEntry.related_strategies || []).join(', '),
			tested_scope: kbSelectedEntry.tested_scope || '',
			key_finding: kbSelectedEntry.key_finding || '',
			failure_reason: kbSelectedEntry.failure_reason || '',
			supporting_runs: (kbSelectedEntry.supporting_runs || []).join(', '),
			contradicting_runs: (kbSelectedEntry.contradicting_runs || []).join(', '),
			untested_blindspots: (kbSelectedEntry.untested_blindspots || []).join('\n'),
			open_questions: (kbSelectedEntry.open_questions || []).join('\n'),
			derived_from: (kbSelectedEntry.derived_from || []).join(', '),
			insight_type: kbSelectedEntry.insight_type || 'RULE',
			supporting_runs_count: Number(kbSelectedEntry.supporting_runs_count || 0),
			boundary_conditions: kbSelectedEntry.boundary_conditions || '',
			body: kbSelectedEntry.body || ''
		};
		kbIsEditing = true;
	}

	function cancelEditKnowledgeEntry() {
		kbIsEditing = false;
		kbCreateCategory = null;
		kbActionError = '';
	}

	async function saveKnowledgeEntry() {
		if ((!kbSelectedEntry && !kbCreateCategory) || kbEditSaving) return;
		if (!kbEditForm.title.trim()) {
			kbActionError = 'Titel darf nicht leer sein.';
			return;
		}
		kbEditSaving = true;
		kbActionError = '';
		try {
			const isCreating = kbCreateCategory !== null;
			const isHypothesis = isCreating
				? kbCreateCategory === 'hypotheses'
				: kbSelectedEntry.category === 'hypotheses';
			const entryIdPayload = isCreating ? null : kbSelectedEntry.id;
			const url = isHypothesis ? '/api/knowledge/hypothesis' : '/api/knowledge/insight';
			const payload = isHypothesis
				? {
						entry_id: entryIdPayload,
						strategy: kbEditForm.strategy,
						title: kbEditForm.title.trim(),
						primary_domain: kbEditForm.primary_domain,
						secondary_domains: parseCsvList(kbEditForm.secondary_domains),
						related_strategies: parseCsvList(kbEditForm.related_strategies),
						supporting_runs: parseIntList(kbEditForm.supporting_runs),
						contradicting_runs: parseIntList(kbEditForm.contradicting_runs),
						tested_scope: kbEditForm.tested_scope.trim(),
						key_finding: kbEditForm.key_finding.trim(),
						failure_reason: kbEditForm.failure_reason.trim() || null,
						untested_blindspots: parseLineList(kbEditForm.untested_blindspots),
						open_questions: parseLineList(kbEditForm.open_questions),
						body: kbEditForm.body,
						replace_fields: true
					}
				: {
						entry_id: entryIdPayload,
						strategy: kbEditForm.strategy,
						title: kbEditForm.title.trim(),
						derived_from: parseCsvList(kbEditForm.derived_from),
						primary_domain: kbEditForm.primary_domain,
						secondary_domains: parseCsvList(kbEditForm.secondary_domains),
						related_strategies: parseCsvList(kbEditForm.related_strategies),
						insight_type: kbEditForm.insight_type.trim() || 'RULE',
						supporting_runs_count: Math.max(0, Number(kbEditForm.supporting_runs_count) || 0),
						tested_scope: kbEditForm.tested_scope.trim(),
						boundary_conditions: kbEditForm.boundary_conditions.trim(),
						body: kbEditForm.body,
						replace_fields: true
					};

			const res = await fetch(url, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(payload)
			});
			const data = await res.json().catch(() => ({}));
			if (!res.ok) {
				throw new Error(data.detail || `HTTP ${res.status}`);
			}
			if (data.entry) {
				kbSelectedEntry = data.entry;
				if (data.entry.domain_index_markdown) {
					kbDomainIndexMd = data.entry.domain_index_markdown;
				}
			}
			kbIsEditing = false;
			kbCreateCategory = null;
			await loadKnowledgeBase();
		} catch (e: any) {
			kbActionError = e?.message || 'Speichern fehlgeschlagen.';
		} finally {
			kbEditSaving = false;
		}
	}

	async function deleteKnowledgeEntry() {
		if (!kbSelectedEntry || kbEditDeleting) return;
		const entryId = kbSelectedEntry.id;
		const title = kbSelectedEntry.title || entryId;
		const referencingIds = kbEntries
			.filter(
				(e: any) =>
					e.id !== entryId &&
					Array.isArray(e.derived_from) &&
					e.derived_from.some((refId: string) => String(refId).toUpperCase() === String(entryId).toUpperCase())
			)
			.map((e: any) => e.id);
		const refWarning =
			referencingIds.length > 0
				? `\n\nHinweis: Folgende Insights verweisen aktuell auf ${entryId} und werden im Frontmatter bereinigt: ${referencingIds.join(', ')}`
				: '';
		if (
			typeof window !== 'undefined' &&
			!window.confirm(`Eintrag ${entryId} ("${title}") wirklich endgültig löschen?${refWarning}`)
		) {
			return;
		}
		kbEditDeleting = true;
		kbActionError = '';
		try {
			const res = await fetch(`/api/knowledge/entry/${encodeURIComponent(entryId)}`, {
				method: 'DELETE'
			});
			const data = await res.json().catch(() => ({}));
			if (!res.ok) {
				throw new Error(data.detail || `HTTP ${res.status}`);
			}
			kbIsEditing = false;
			kbSelectedEntry = null;
			await loadKnowledgeBase();
		} catch (e: any) {
			kbActionError = e?.message || 'Löschen fehlgeschlagen.';
		} finally {
			kbEditDeleting = false;
		}
	}

	async function loadKnowledgeBase() {
		isKbLoading = true;
		try {
			const params = new URLSearchParams({
				strategy: kbSelectedStrategy,
				domain: kbSelectedDomain,
				category: kbSelectedCategory,
				bucket: kbSelectedBucket
			});
			if (kbSearchQuery.trim()) {
				params.set('query', kbSearchQuery.trim());
			}
			const res = await fetch(`/api/knowledge?${params.toString()}`);
			if (res.ok) {
				const data = await res.json();
				kbEntries = data.entries || [];
				if (data.strategies?.length) kbStrategies = data.strategies;
				if (data.domains?.length) kbDomains = data.domains;
				kbDomainIndexMd = data.domain_index_markdown || '';
				if (kbSelectedEntry) {
					const updated = kbEntries.find((e: any) => e.id === kbSelectedEntry.id);
					if (updated) kbSelectedEntry = updated;
				} else if (kbEntries.length > 0) {
					kbSelectedEntry = kbEntries[0];
				}
			}
		} catch (e) {
			console.warn('Could not load knowledge base:', e);
		} finally {
			isKbLoading = false;
		}
	}

	async function openEntry(entryId: string) {
		if (!entryId) return;
		kbIsEditing = false;
		kbActionError = '';
		kbSelectedStrategy = 'all';
		kbSelectedDomain = 'all';
		kbSelectedCategory = 'all';
		kbSelectedBucket = 'all';
		kbSearchQuery = '';
		try {
			const res = await fetch(`/api/knowledge/entry/${encodeURIComponent(entryId)}`);
			if (res.ok) {
				const detail = await res.json();
				kbSelectedEntry = detail;
				if (detail.domain_index_markdown) {
					kbDomainIndexMd = detail.domain_index_markdown;
				}
			} else if (res.status === 404) {
				kbActionError = `Eintrag ${entryId} wurde nicht gefunden (evtl. gelöscht).`;
			} else {
				kbActionError = `Eintrag ${entryId} konnte nicht geladen werden (HTTP ${res.status}).`;
			}
		} catch (e) {
			console.warn('Could not open knowledge entry:', e);
			kbActionError = `Eintrag ${entryId} konnte nicht geladen werden.`;
		}
	}

	$effect(() => {
		loadKnowledgeBase();
	});

	$effect(() => {
		if (initialEntryId) {
			const targetId = initialEntryId;
			openEntry(targetId);
			onEntryHandled?.();
		}
	});
</script>

<!-- Tab 4: Modular LLM-Wiki Knowledge Base -->
<div class="w-full flex flex-col space-y-4 max-w-7xl mx-auto pb-16">
	<div class="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
		<div>
			<h2 class="text-sm font-bold text-white flex items-center gap-2">
				<Bookmark class="h-4 w-4 text-sky-400" />
				<span>Knowledge Base (Modulares 8-Domänen LLM-Wiki)</span>
			</h2>
			<p class="text-xs text-slate-400">
				Session-übergreifende Hypothesen-Akten & destillierte Insights &bull; Dead-Ends & Open-Loops First &bull; Single Source of Truth im YAML-Frontmatter
			</p>
		</div>

		<div class="flex flex-wrap items-center gap-2 w-full md:w-auto">
			<input
				type="text"
				bind:value={kbSearchQuery}
				oninput={loadKnowledgeBase}
				placeholder="Suche in Hxxx / Ixxx / Blindspots..."
				class="w-full sm:w-auto sm:flex-1 md:flex-initial rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 sm:py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none md:w-56"
			/>
			<button
				type="button"
				onclick={() => (mobileKbFiltersOpen = !mobileKbFiltersOpen)}
				class="md:hidden flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800 transition"
			>
				<Filter class="h-3.5 w-3.5 text-sky-400" />
				<span>Filter</span>
				{#if activeKbFilterCount > 0}
					<span class="rounded-full bg-sky-600 px-1.5 py-0.5 text-[10px] font-bold text-white leading-none">
						{activeKbFilterCount}
					</span>
				{/if}
				{#if mobileKbFiltersOpen}
					<ChevronUp class="h-3.5 w-3.5 text-slate-400" />
				{:else}
					<ChevronDown class="h-3.5 w-3.5 text-slate-400" />
				{/if}
			</button>
			<select
				bind:value={kbSelectedStrategy}
				onchange={loadKnowledgeBase}
				class="{mobileKbFiltersOpen ? 'block' : 'hidden md:block'} w-full sm:w-auto rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 sm:py-1.5 text-xs text-white"
			>
				<option value="all">Alle Strategien</option>
				{#each kbStrategies as st}
					<option value={st.slug}>{st.label} ({st.slug})</option>
				{/each}
			</select>
			<select
				bind:value={kbSelectedCategory}
				onchange={loadKnowledgeBase}
				class="{mobileKbFiltersOpen ? 'block' : 'hidden md:block'} w-full sm:w-auto rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 sm:py-1.5 text-xs text-white"
			>
				<option value="all">Hypotheses & Insights</option>
				<option value="hypotheses">Nur Hypotheses (Hxxx)</option>
				<option value="insights">Nur Insights (Ixxx)</option>
			</select>
			<select
				bind:value={kbSelectedBucket}
				onchange={loadKnowledgeBase}
				class="{mobileKbFiltersOpen ? 'block' : 'hidden md:block'} w-full sm:w-auto rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 sm:py-1.5 text-xs text-white"
			>
				<option value="all">Alle Prioritäts-Stufen</option>
				<option value="CONTRADICTED">CONTRADICTED (Dead-Ends)</option>
				<option value="OPEN">OPEN (Blindspots / Offene Fragen)</option>
				<option value="SUPPORTED">SUPPORTED (Im Scope gestützt)</option>
				<option value="GUARDRAIL">GUARDRAIL (Warnregel)</option>
				<option value="RULE">RULE (Destillierte Regel)</option>
			</select>
			<button
				type="button"
				onclick={() => startCreateKnowledgeEntry('hypotheses')}
				class="flex items-center gap-1 rounded-lg bg-sky-600 hover:bg-sky-500 px-3 py-1.5 text-xs font-semibold text-white transition"
			>
				<Plus class="h-3.5 w-3.5" />
				<span>Neue Akte / Regel</span>
			</button>
			<button
				type="button"
				onclick={loadKnowledgeBase}
				class="flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-2 sm:py-1.5 text-xs text-slate-200 hover:bg-slate-700"
			>
				<RefreshCw class="h-3.5 w-3.5 {isKbLoading ? 'animate-spin text-sky-400' : ''}" />
				<span>Sync</span>
			</button>
		</div>
	</div>

	<!-- 8 Domain Filter Pills -->
	<div class="{mobileKbFiltersOpen ? 'flex' : 'hidden md:flex'} flex-wrap items-center gap-1.5 bg-slate-900/70 border border-slate-800 rounded-xl p-2">
		<button
			type="button"
			onclick={() => { kbSelectedDomain = 'all'; loadKnowledgeBase(); }}
			class="rounded-lg px-2.5 py-1.5 sm:py-1 text-[11px] font-semibold transition {kbSelectedDomain === 'all' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white hover:bg-slate-800'}"
		>
			Alle 8 Domänen
		</button>
		{#each kbDomains as dom}
			<button
				type="button"
				title={dom.slug}
				onclick={() => { kbSelectedDomain = dom.slug; loadKnowledgeBase(); }}
				class="rounded-lg px-2.5 py-1.5 sm:py-1 text-[11px] font-medium transition {kbSelectedDomain === dom.slug ? 'bg-sky-600 text-white font-semibold' : 'text-slate-400 hover:text-white hover:bg-slate-800'}"
			>
				{formatDomainLabel(dom.slug)}
			</button>
		{/each}
	</div>

	<!-- Main Knowledge Base Split Grid -->
	<div class="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
		<!-- Left Column: Ordered Entries List (Dead-Ends & Open-Loops First) -->
		<div class="lg:col-span-5 flex flex-col gap-2.5 max-h-[75vh] overflow-y-auto pr-1">
			{#each kbEntries as item}
				<button
					type="button"
					onclick={() => selectKnowledgeEntry(item)}
					class="w-full text-left rounded-xl border p-3.5 transition {kbSelectedEntry?.id === item.id ? 'border-sky-500 bg-slate-900 shadow-lg' : 'border-slate-800 bg-slate-900/60 hover:border-slate-700 hover:bg-slate-900/90'}"
				>
					<div class="flex flex-wrap items-center justify-between gap-2 mb-1.5">
						<div class="flex items-center gap-1.5">
							<span class="rounded bg-slate-950 px-2 py-0.5 font-mono text-[11px] font-bold text-sky-400 border border-slate-700">
								{item.id}
							</span>
							{#if item.bucket === 'CONTRADICTED'}
								<span class="rounded bg-rose-500/20 px-2 py-0.5 text-[10px] font-bold text-rose-300 border border-rose-500/40">
									DEAD END / CONTRADICTED
								</span>
							{:else if item.bucket === 'OPEN'}
								<span class="rounded bg-amber-500/20 px-2 py-0.5 text-[10px] font-bold text-amber-300 border border-amber-500/40">
									OPEN LOOP / BLINDSPOTS
								</span>
							{:else if item.bucket === 'GUARDRAIL'}
								<span class="rounded bg-rose-500/15 px-2 py-0.5 text-[10px] font-bold text-rose-300 border border-rose-500/30">
									GUARDRAIL
								</span>
							{:else if item.bucket === 'SUPPORTED'}
								<span class="rounded bg-emerald-500/20 px-2 py-0.5 text-[10px] font-bold text-emerald-300 border border-emerald-500/40">
									SUPPORTED IN SCOPE
								</span>
							{:else}
								<span class="rounded bg-sky-500/20 px-2 py-0.5 text-[10px] font-bold text-sky-300 border border-sky-500/40">
									{item.bucket}
								</span>
							{/if}
						</div>
						<span class="text-[10px] font-mono text-slate-400">
							{item.strategy_label || item.strategy}
						</span>
					</div>

					<div class="text-xs font-bold text-white mb-1">{item.title}</div>

					<div class="flex flex-wrap items-center gap-1.5 text-[10px] text-slate-400 mb-2">
						<span title={item.primary_domain} class="rounded bg-slate-950 px-1.5 py-0.5 border border-slate-800 text-slate-300 font-medium">
							{formatDomainLabel(item.primary_domain)}
						</span>
						{#if item.secondary_domains?.length}
							{#each item.secondary_domains as sd}
								<span title={sd} class="rounded bg-slate-950/60 px-1.5 py-0.5 border border-slate-800/60 text-slate-400">
									+{formatDomainLabel(sd)}
								</span>
							{/each}
						{/if}
					</div>

					{#if item.category === 'hypotheses'}
						<div class="flex items-center gap-3 text-[11px] text-slate-300">
							<span class="text-emerald-400 font-semibold">Gestützt: {item.supporting_runs?.length || 0}</span>
							<span class="text-rose-400 font-semibold">Widerlegt: {item.contradicting_runs?.length || 0}</span>
						</div>
						{#if item.failure_reason}
							<div class="mt-1.5 rounded bg-rose-950/50 border border-rose-800/60 p-2 text-[11px] text-rose-200">
								<strong>Dead-End Ursache:</strong> {item.failure_reason}
							</div>
						{:else if item.open_questions?.length}
							<div class="mt-1.5 rounded bg-amber-950/40 border border-amber-800/50 p-2 text-[11px] text-amber-200">
								<strong>Offene Frage:</strong> {item.open_questions[0]}
							</div>
						{/if}
					{:else}
						<div class="text-[11px] text-slate-300">
							Abgeleitet aus: <span class="font-mono text-sky-300">{(item.derived_from || []).join(', ')}</span>
						</div>
						{#if item.boundary_conditions}
							<div class="mt-1.5 rounded bg-slate-950 border border-slate-800 p-2 text-[11px] text-slate-300">
								<strong>Gültigkeitsgrenze:</strong> {item.boundary_conditions}
							</div>
						{/if}
					{/if}
				</button>
			{/each}

			{#if isKbLoading && kbEntries.length === 0}
				<div class="space-y-2.5">
					{#each [1, 2, 3] as _}
						<div class="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5 animate-pulse space-y-2">
							<div class="flex gap-2">
								<div class="h-4 w-16 rounded bg-slate-800"></div>
								<div class="h-4 w-28 rounded bg-slate-800"></div>
							</div>
							<div class="h-3.5 w-4/5 rounded bg-slate-800"></div>
							<div class="h-3 w-1/2 rounded bg-slate-800/70"></div>
						</div>
					{/each}
				</div>
			{:else if kbEntries.length === 0}
				<div class="rounded-xl border border-dashed border-slate-800 p-8 text-center text-xs text-slate-500">
					Keine Einträge für diese Filterkombination vorhanden.
				</div>
			{/if}
		</div>

		<!-- Right Column: Dossier & Deep _index.md Inspector -->
		<div class="lg:col-span-7 rounded-xl border border-slate-800 bg-slate-900/90 p-5 shadow-xl">
			{#if kbCreateCategory !== null || kbSelectedEntry}
				<div class="flex flex-wrap items-start justify-between gap-3 border-b border-slate-800 pb-4 mb-4">
					<div>
						{#if kbCreateCategory !== null}
							<div class="flex flex-wrap items-center gap-2 mb-1.5">
								<span class="rounded bg-emerald-500/20 px-2 py-0.5 font-mono text-xs font-bold text-emerald-300 border border-emerald-500/30">
									NEU (Auto-ID)
								</span>
								<div class="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-[11px]">
									<button
										type="button"
										onclick={() => startCreateKnowledgeEntry('hypotheses')}
										class="rounded px-2.5 py-1 font-medium transition {kbCreateCategory === 'hypotheses' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'}"
									>
										Hypothese (Hxxx)
									</button>
									<button
										type="button"
										onclick={() => startCreateKnowledgeEntry('insights')}
										class="rounded px-2.5 py-1 font-medium transition {kbCreateCategory === 'insights' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'}"
									>
										Insight / Regel (Ixxx)
									</button>
								</div>
							</div>
							<h3 class="text-base font-bold text-white">
								{kbCreateCategory === 'hypotheses' ? 'Neue Hypothesen-Akte anlegen' : 'Neues Strategie-Insight / Guardrail anlegen'}
							</h3>
						{:else if kbSelectedEntry}
							<div class="flex items-center gap-2 mb-1">
								<span class="rounded bg-sky-500/20 px-2 py-0.5 font-mono text-xs font-bold text-sky-300 border border-sky-500/30">
									{kbSelectedEntry.id}
								</span>
								<span class="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
									{kbSelectedEntry.file_path}
								</span>
							</div>
							<h3 class="text-base font-bold text-white">{kbSelectedEntry.title}</h3>
						{/if}
					</div>

					<div class="flex flex-wrap items-center gap-2">
						{#if !kbIsEditing}
							<button
								type="button"
								onclick={startEditKnowledgeEntry}
								class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 hover:text-white transition"
							>
								<Sliders class="w-3.5 h-3.5 text-amber-400" />
								Bearbeiten
							</button>
						{:else}
							<button
								type="button"
								onclick={saveKnowledgeEntry}
								disabled={kbEditSaving}
								class="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 transition disabled:opacity-50"
							>
								<Save class="w-3.5 h-3.5" />
								{kbEditSaving ? 'Speichert...' : 'Speichern'}
							</button>
							<button
								type="button"
								onclick={cancelEditKnowledgeEntry}
								disabled={kbEditSaving}
								class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-700 transition disabled:opacity-50"
							>
								<X class="w-3.5 h-3.5" />
								Abbrechen
							</button>
						{/if}
						{#if kbCreateCategory === null && kbSelectedEntry}
							<button
								type="button"
								onclick={deleteKnowledgeEntry}
								disabled={kbEditDeleting || kbEditSaving}
								class="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-950/50 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-900/60 transition disabled:opacity-50"
							>
								<Trash2 class="w-3.5 h-3.5" />
								{kbEditDeleting ? 'Löscht...' : 'Löschen'}
							</button>
							<button
								type="button"
								onclick={() => (kbShowRawIndex = !kbShowRawIndex)}
								class="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-sky-300 hover:bg-slate-700 transition"
							>
								{kbShowRawIndex ? 'Dossier-Ansicht zeigen' : 'Generierte _index.md prüfen'}
							</button>
						{/if}
					</div>
				</div>

				{#if kbActionError}
					<div class="mb-4 flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-950/50 px-3.5 py-2.5 text-xs text-rose-200">
						<CircleAlert class="w-4 h-4 shrink-0 text-rose-400" />
						<span>{kbActionError}</span>
					</div>
				{/if}

				{#if kbShowRawIndex && kbSelectedEntry}
					<div class="space-y-2">
						<div class="text-xs font-semibold text-slate-400">
							Deterministisch aus dem YAML-Frontmatter generierte <code class="text-sky-300">_index.md</code> (Single Source of Truth):
						</div>
						<pre class="rounded-lg border border-slate-800 bg-slate-950 p-4 font-mono text-xs text-slate-200 overflow-x-auto whitespace-pre-wrap">{kbSelectedEntry.domain_index_markdown || kbDomainIndexMd || 'Wähle einen Eintrag oder eine Domäne.'}</pre>
					</div>
				{:else if kbIsEditing}
					<div class="space-y-4">
						<div class="grid grid-cols-1 sm:grid-cols-2 gap-3 rounded-lg border border-slate-800 bg-slate-950/80 p-4 text-xs">
							<div class="sm:col-span-2">
								<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-title">Titel</label>
								<input
									id="kb-edit-title"
									type="text"
									bind:value={kbEditForm.title}
									class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
								/>
							</div>
							<div>
								<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-strategy">Strategie</label>
								<select
									id="kb-edit-strategy"
									bind:value={kbEditForm.strategy}
									class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
								>
									{#each kbStrategies as strat}
										<option value={strat.slug}>{strat.label}</option>
									{/each}
								</select>
							</div>
							<div>
								<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-domain">Primär-Domäne</label>
								<select
									id="kb-edit-domain"
									bind:value={kbEditForm.primary_domain}
									class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
								>
									{#each kbDomains as dom}
										<option value={dom.slug}>{dom.label}</option>
									{/each}
								</select>
							</div>
							<div>
								<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-scope">Getesteter Scope</label>
								<input
									id="kb-edit-scope"
									type="text"
									bind:value={kbEditForm.tested_scope}
									placeholder="z.B. SPX 2022-2025, 45 DTE"
									class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
								/>
							</div>
							<div>
								<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-sec-domains">Sekundär-Domänen (Komma-getrennt)</label>
								<input
									id="kb-edit-sec-domains"
									type="text"
									bind:value={kbEditForm.secondary_domains}
									placeholder="02_entry_and_filters, 04_sizing_and_risk"
									class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
								/>
							</div>
							<div class="sm:col-span-2">
								<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-rel-strats">Verwandte Strategien (Komma-getrennt)</label>
								<input
									id="kb-edit-rel-strats"
									type="text"
									bind:value={kbEditForm.related_strategies}
									placeholder="put_credit_spread, short_strangle"
									class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
								/>
							</div>

							{#if (kbCreateCategory ?? kbSelectedEntry?.category) === 'hypotheses'}
								<div class="sm:col-span-2">
									<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-finding">Kernaussage (Key Finding)</label>
									<input
										id="kb-edit-finding"
										type="text"
										bind:value={kbEditForm.key_finding}
										class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
									/>
								</div>
								<div class="sm:col-span-2">
									<label class="block text-[10px] uppercase font-bold text-rose-300 mb-1" for="kb-edit-failure">Dead-End / Falsifikations-Grund (leer lassen = nicht widerlegt)</label>
									<input
										id="kb-edit-failure"
										type="text"
										bind:value={kbEditForm.failure_reason}
										class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
									/>
								</div>
								<div>
									<label class="block text-[10px] uppercase font-bold text-emerald-400 mb-1" for="kb-edit-sup-runs">Stützende Run-IDs (Komma-getrennt)</label>
									<input
										id="kb-edit-sup-runs"
										type="text"
										bind:value={kbEditForm.supporting_runs}
										placeholder="101, 102"
										class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
									/>
								</div>
								<div>
									<label class="block text-[10px] uppercase font-bold text-rose-400 mb-1" for="kb-edit-con-runs">Widerlegende Run-IDs (Komma-getrennt)</label>
									<input
										id="kb-edit-con-runs"
										type="text"
										bind:value={kbEditForm.contradicting_runs}
										placeholder="103"
										class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
									/>
								</div>
								<div>
									<label class="block text-[10px] uppercase font-bold text-amber-300 mb-1" for="kb-edit-blindspots">Ungetestete Blindspots (1 pro Zeile)</label>
									<textarea
										id="kb-edit-blindspots"
										rows="3"
										bind:value={kbEditForm.untested_blindspots}
										class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
									></textarea>
								</div>
								<div>
									<label class="block text-[10px] uppercase font-bold text-sky-300 mb-1" for="kb-edit-questions">Offene Forschungsfragen (1 pro Zeile)</label>
									<textarea
										id="kb-edit-questions"
										rows="3"
										bind:value={kbEditForm.open_questions}
										class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
									></textarea>
								</div>
							{:else}
								<div>
									<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-insight-type">Insight-Typ</label>
									<select
										id="kb-edit-insight-type"
										bind:value={kbEditForm.insight_type}
										class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
									>
										<option value="RULE">RULE</option>
										<option value="GUARDRAIL">GUARDRAIL</option>
										<option value="PLAYBOOK">PLAYBOOK</option>
										<option value="REGIME_CONDITION">REGIME_CONDITION</option>
										{#if kbEditForm.insight_type === 'ANTI_RULE'}
											<option value="ANTI_RULE">ANTI_RULE (Legacy)</option>
										{/if}
									</select>
								</div>
								<div>
									<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-sup-count">Stützende Runs (Anzahl)</label>
									<input
										id="kb-edit-sup-count"
										type="number"
										min="0"
										bind:value={kbEditForm.supporting_runs_count}
										class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
									/>
								</div>
								<div class="sm:col-span-2">
									<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-derived">Abgeleitet aus Hypothesen (Komma-getrennt)</label>
									<input
										id="kb-edit-derived"
										type="text"
										bind:value={kbEditForm.derived_from}
										placeholder="H001, H002"
										class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
									/>
								</div>
								<div class="sm:col-span-2">
									<label class="block text-[10px] uppercase font-bold text-amber-300 mb-1" for="kb-edit-boundary">Gültigkeitsgrenzen (Boundary Conditions)</label>
									<input
										id="kb-edit-boundary"
										type="text"
										bind:value={kbEditForm.boundary_conditions}
										class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
									/>
								</div>
							{/if}
						</div>

						<div class="rounded-lg border border-slate-800 bg-slate-950 p-4">
							<label class="block text-[10px] uppercase font-bold text-slate-400 mb-2" for="kb-edit-body">Markdown Dossier-Inhalt</label>
							<textarea
								id="kb-edit-body"
								rows="12"
								bind:value={kbEditForm.body}
								class="w-full rounded-lg border border-slate-700 bg-slate-900 p-3 font-mono text-xs text-slate-100 leading-relaxed focus:border-sky-500 focus:outline-none"
							></textarea>
						</div>

						<div class="flex items-center justify-end gap-2">
							<button
								type="button"
								onclick={cancelEditKnowledgeEntry}
								disabled={kbEditSaving}
								class="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-medium text-slate-300 hover:bg-slate-700 transition disabled:opacity-50"
							>
								Abbrechen
							</button>
							<button
								type="button"
								onclick={saveKnowledgeEntry}
								disabled={kbEditSaving}
								class="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500 transition disabled:opacity-50"
							>
								<Save class="w-3.5 h-3.5" />
								{kbEditSaving ? 'Speichert...' : kbCreateCategory ? 'Erstellen & Indizieren' : 'Änderungen speichern'}
							</button>
						</div>
					</div>
				{:else if kbSelectedEntry}
					<!-- YAML Frontmatter Facts Grid -->
					<div class="grid grid-cols-1 sm:grid-cols-2 gap-3 rounded-lg border border-slate-800 bg-slate-950/80 p-3.5 mb-4 text-xs">
						<div>
							<span class="text-[10px] uppercase text-slate-400 block">Strategie & Primär-Domäne</span>
							<span class="font-semibold text-white">{kbSelectedEntry.strategy_label || kbSelectedEntry.strategy}</span>
							<span class="font-mono text-sky-400 block">{kbSelectedEntry.primary_domain}</span>
						</div>
						<div>
							<span class="text-[10px] uppercase text-slate-400 block">Getesteter Scope</span>
							<span class="font-medium text-slate-200">{kbSelectedEntry.tested_scope || 'Nicht spezifiziert'}</span>
						</div>

						{#if kbSelectedEntry.category === 'hypotheses'}
							<div>
								<span class="text-[10px] uppercase text-slate-400 block">Empirische Run-Bilanz</span>
								<span class="text-emerald-400 font-semibold">
									Gestützt durch Runs: {(kbSelectedEntry.supporting_runs || []).join(', ') || 'Keine'}
								</span>
								<span class="text-rose-400 font-semibold block">
									Widerlegt durch Runs: {(kbSelectedEntry.contradicting_runs || []).join(', ') || 'Keine'}
								</span>
							</div>
							<div>
								<span class="text-[10px] uppercase text-slate-400 block">Sekundär-Domänen & Querverweise</span>
								<span class="font-mono text-slate-300">
									{(kbSelectedEntry.secondary_domains || []).join(', ') || 'Keine'}
								</span>
							</div>
						{:else}
							<div>
								<span class="text-[10px] uppercase text-slate-400 block">Abgeleitet aus Hypothesen (derived_from)</span>
								<div class="flex flex-wrap gap-1 mt-1">
									{#each kbSelectedEntry.derived_from || [] as hid}
										<button
											type="button"
											onclick={() => openEntry(hid)}
											class="rounded bg-sky-500/20 border border-sky-500/40 px-2 py-0.5 font-mono text-[11px] font-bold text-sky-300 hover:bg-sky-500/30"
										>
											{hid}
										</button>
									{/each}
								</div>
							</div>
							<div>
								<span class="text-[10px] uppercase text-slate-400 block">Gültigkeitsgrenzen (Boundary Conditions)</span>
								<span class="text-amber-300">{kbSelectedEntry.boundary_conditions || '-'}</span>
							</div>
						{/if}
					</div>

					{#if kbSelectedEntry.failure_reason}
						<div class="rounded-lg border border-rose-500/40 bg-rose-950/40 p-3.5 mb-4 text-xs text-rose-200">
							<div class="font-bold text-rose-300 mb-1">Dead-End / Falsifikations-Grund (Nicht wiederholen!):</div>
							{kbSelectedEntry.failure_reason}
						</div>
					{/if}

					{#if kbSelectedEntry.untested_blindspots?.length}
						<div class="rounded-lg border border-amber-500/30 bg-amber-950/30 p-3.5 mb-4 text-xs">
							<div class="font-bold text-amber-300 mb-1">Ungetestete Blindspots & Grenzen:</div>
							<ul class="list-disc list-inside space-y-1 text-amber-100">
								{#each kbSelectedEntry.untested_blindspots as bs}
									<li>{bs}</li>
								{/each}
							</ul>
						</div>
					{/if}

					{#if kbSelectedEntry.open_questions?.length}
						<div class="rounded-lg border border-sky-500/30 bg-sky-950/30 p-3.5 mb-4 text-xs">
							<div class="font-bold text-sky-300 mb-1">Offene Forschungsfragen für Folge-Sessions:</div>
							<ul class="list-disc list-inside space-y-1 text-sky-100">
								{#each kbSelectedEntry.open_questions as oq}
									<li>{oq}</li>
								{/each}
							</ul>
						</div>
					{/if}

					<div class="rounded-lg border border-slate-800 bg-slate-950 p-4">
						<div class="text-[10px] uppercase font-bold text-slate-400 mb-2">Markdown Dossier-Inhalt</div>
						<pre class="font-sans text-xs text-slate-200 whitespace-pre-wrap leading-relaxed">{kbSelectedEntry.body}</pre>
					</div>
				{/if}
			{:else}
				<div class="p-12 text-center text-xs text-slate-500">
					Wähle links eine Hypothesen-Akte oder ein Insight aus, um alle Frontmatter-Evidenzen, Blindspots und das generierte Index-Dokument einzusehen.
				</div>
			{/if}
		</div>
	</div>
</div>
