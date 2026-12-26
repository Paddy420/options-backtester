<script lang="ts">
	import {
		TrendingUp,
		Sliders,
		Sparkles,
		BarChart3,
		Bookmark,
		Database
	} from '@lucide/svelte';
	import type { HealthStatus, WorkspaceTab } from '#lib/utils/formatters.ts';

	let {
		activeTab,
		isSweeping = false,
		healthStatus = null,
		onSwitchTab
	}: {
		activeTab: WorkspaceTab;
		isSweeping?: boolean;
		healthStatus?: HealthStatus | null;
		onSwitchTab: (tab: WorkspaceTab) => void;
	} = $props();
</script>

<header class="sticky top-0 z-30 flex flex-wrap lg:flex-nowrap min-h-14 lg:h-14 flex-shrink-0 items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/95 backdrop-blur px-3.5 sm:px-5 py-2 lg:py-0">
	<div class="flex items-center gap-2.5 sm:gap-3 min-w-0 order-1">
		<div class="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-lg bg-sky-500/20 text-sky-400">
			<TrendingUp class="h-5 w-5" />
		</div>
		<div class="min-w-0">
			<div class="flex items-center gap-2">
				<h1 class="text-sm font-bold tracking-tight text-white truncate">Options Backtester & Lab</h1>
				<span class="flex-shrink-0 rounded bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-sky-400 border border-sky-500/20">Studio v2</span>
			</div>
			<p class="hidden sm:block text-[11px] text-slate-400 truncate">
				Polars Vector Engine &bull; {healthStatus?.model ? `${healthStatus.model} Co-Pilot` : 'Gemini Co-Pilot'}
			</p>
		</div>
	</div>

	<!-- Main Workspace Tabs -->
	<nav aria-label="Hauptnavigation" class="order-3 lg:order-2 w-full lg:w-auto flex items-center gap-1 rounded-lg bg-slate-950/70 p-1 border border-slate-800 overflow-x-auto max-w-full">
		<button
			onclick={() => onSwitchTab('studio')}
			class="flex flex-shrink-0 items-center gap-1.5 sm:gap-2 rounded-md px-2.5 sm:px-3.5 py-1.5 text-xs font-medium whitespace-nowrap transition {activeTab ===
			'studio'
				? 'bg-sky-600 text-white shadow-sm'
				: 'text-slate-400 hover:text-white hover:bg-slate-800/50'}"
		>
			<Sliders class="h-3.5 w-3.5" />
			Strategy Studio
		</button>
		<button
			onclick={() => onSwitchTab('lab')}
			class="flex flex-shrink-0 items-center gap-1.5 sm:gap-2 rounded-md px-2.5 sm:px-3.5 py-1.5 text-xs font-medium whitespace-nowrap transition {activeTab ===
			'lab'
				? 'bg-sky-600 text-white shadow-sm'
				: 'text-slate-400 hover:text-white hover:bg-slate-800/50'}"
		>
			<Sparkles class="h-3.5 w-3.5" />
			Research Lab
			{#if isSweeping}
				<span class="h-2 w-2 rounded-full bg-emerald-400 animate-pulse" title="Forschung läuft im Hintergrund"></span>
			{/if}
		</button>
		<button
			onclick={() => onSwitchTab('experiments')}
			class="flex flex-shrink-0 items-center gap-1.5 sm:gap-2 rounded-md px-2.5 sm:px-3.5 py-1.5 text-xs font-medium whitespace-nowrap transition {activeTab ===
			'experiments'
				? 'bg-sky-600 text-white shadow-sm'
				: 'text-slate-400 hover:text-white hover:bg-slate-800/50'}"
		>
			<BarChart3 class="h-3.5 w-3.5" />
			Leaderboard
		</button>
		<button
			onclick={() => onSwitchTab('knowledge')}
			class="flex flex-shrink-0 items-center gap-1.5 sm:gap-2 rounded-md px-2.5 sm:px-3.5 py-1.5 text-xs font-medium whitespace-nowrap transition {activeTab ===
			'knowledge'
				? 'bg-sky-600 text-white shadow-sm'
				: 'text-slate-400 hover:text-white hover:bg-slate-800/50'}"
		>
			<Bookmark class="h-3.5 w-3.5" />
			Knowledge Base
		</button>
		<button
			onclick={() => onSwitchTab('data')}
			class="flex flex-shrink-0 items-center gap-1.5 sm:gap-2 rounded-md px-2.5 sm:px-3.5 py-1.5 text-xs font-medium whitespace-nowrap transition {activeTab ===
			'data'
				? 'bg-sky-600 text-white shadow-sm'
				: 'text-slate-400 hover:text-white hover:bg-slate-800/50'}"
		>
			<Database class="h-3.5 w-3.5" />
			Daten & Parquet
		</button>
	</nav>

	<!-- Status & System Indicators -->
	<div class="flex flex-shrink-0 items-center gap-2 sm:gap-3 order-2 lg:order-3">
		{#if healthStatus}
			{#if healthStatus.agent_live}
				<span
					title={`API Online • Model: ${healthStatus.model || 'active'}`}
					class="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-2 sm:px-2.5 py-0.5 sm:py-1 text-[10px] sm:text-[11px] font-medium text-emerald-400 border border-emerald-500/20 whitespace-nowrap"
				>
					<span class="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse"></span>
					<span><span class="hidden sm:inline">Agent&nbsp;</span>Live</span>
				</span>
			{:else}
				<span
					title={healthStatus.agent_last_error || 'Co-Pilot Agent nicht live (Offline/Fallback)'}
					class="inline-flex items-center gap-1.5 rounded-full bg-amber-500/10 px-2 sm:px-2.5 py-0.5 sm:py-1 text-[10px] sm:text-[11px] font-medium text-amber-300 border border-amber-500/20 whitespace-nowrap"
				>
					<span class="h-1.5 w-1.5 rounded-full bg-amber-400"></span>
					<span><span class="hidden sm:inline">Engine OK &bull;&nbsp;</span>Agent Offline</span>
				</span>
			{/if}
		{:else}
			<span title="Systemstatus wird geladen" class="inline-flex items-center gap-1.5 rounded-full bg-slate-800/80 px-2 sm:px-2.5 py-0.5 sm:py-1 text-[10px] sm:text-[11px] font-medium text-slate-400 border border-slate-700 whitespace-nowrap">
				<span class="h-1.5 w-1.5 rounded-full bg-slate-400 animate-pulse"></span>
				<span>Status...</span>
			</span>
		{/if}
	</div>
</header>
