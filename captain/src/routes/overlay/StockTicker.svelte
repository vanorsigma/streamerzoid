<script lang="ts">
  import { onMount } from 'svelte';
  import { GLOBAL_PROVIDER_REGISTRY } from './stock/providers';
  import { DEFAULT_STOCK_ICON } from './stock/icons';
  import { formatTickerValue, nextTickerPrice, type TickerPrice } from './stock/ticker';

  const REPEAT_COUNT = 4;
  const REPEAT_INDICES = Array.from({ length: REPEAT_COUNT }, (_, i) => i);
  const GROUPS = [0, 1];
  const providers = GLOBAL_PROVIDER_REGISTRY.getAll();
  let prices = $state<Record<string, TickerPrice>>(
    Object.fromEntries(providers.map((p) => [p.symbol, { value: p.current, up: true }]))
  );

  onMount(() => {
    const unsubscribers = providers.map((provider) =>
      provider.subscribe((value) => {
        prices[provider.symbol] = nextTickerPrice(prices[provider.symbol]?.value, value);
      })
    );

    return () => unsubscribers.forEach((unsubscribe) => unsubscribe());
  });
</script>

<div class="ticker">
  <div class="ticker-accent"></div>
  <div class="ticker-badge">
    <span class="pulse"></span>
    <span>LIVE STOCKS</span>
  </div>
  <div class="ticker-viewport">
    <div class="ticker-track">
      {#each GROUPS as group (group)}
        <div class="ticker-group" aria-hidden={group === 1 ? 'true' : undefined}>
          {#each REPEAT_INDICES as repeat (repeat)}
            {#each providers as provider (provider.symbol)}
              {@const price = prices[provider.symbol]}
              <div class="ticker-entry" style:--stock-color={provider.color ?? 'red'}>
                <span class="color-bar"></span>
                <span class="stock-icon" aria-hidden="true">
                  <!-- eslint-disable-next-line svelte/no-at-html-tags -->
                  {@html provider.icon ?? DEFAULT_STOCK_ICON}
                </span>
                <span class="symbol">{provider.symbol}</span>
                <span class="price-chip" class:up={price.up} class:down={!price.up}>
                  <span class="arrow">{price.up ? '▲' : '▼'}</span>
                  <span>{formatTickerValue(price.value)}</span>
                </span>
              </div>
            {/each}
          {/each}
        </div>
      {/each}
    </div>
  </div>
</div>

<style>
  .ticker {
    position: relative;
    display: flex;
    align-items: center;
    width: 100%;
    height: 100%;
    box-sizing: border-box;
    overflow: hidden;
    font-family: 'Fredoka One', system-ui, sans-serif;
    background: rgba(14, 17, 28, 0.84);
    backdrop-filter: blur(10px);
    box-shadow: 0 -4px 24px rgba(0, 0, 0, 0.45);
  }

  .ticker-accent {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 3px;
    background: linear-gradient(90deg, #4f46e5, #3b82f6, #00e5ff, #ffd700, #f72d21);
  }

  .ticker-badge {
    display: flex;
    align-items: center;
    gap: 10px;
    height: 100%;
    padding: 0 36px 0 24px;
    background: linear-gradient(135deg, #4f46e5, #2563eb);
    color: #fff;
    font-size: 18px;
    letter-spacing: 0.06em;
    flex-shrink: 0;
    clip-path: polygon(0 0, 100% 0, 92% 100%, 0 100%);
  }

  .pulse {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: #4ade80;
    box-shadow: 0 0 10px #4ade80;
    animation: live-pulse 1.5s ease-in-out infinite;
  }

  @keyframes live-pulse {
    0%,
    100% {
      opacity: 1;
      transform: scale(1);
    }
    50% {
      opacity: 0.45;
      transform: scale(0.8);
    }
  }

  .ticker-viewport {
    flex: 1;
    min-width: 0;
    height: 100%;
    overflow: hidden;
    mask-image: linear-gradient(
      to right,
      transparent 0,
      #000 40px,
      #000 calc(100% - 40px),
      transparent 100%
    );
  }

  .ticker-track {
    display: flex;
    width: max-content;
    height: 100%;
    will-change: transform;
    animation: ticker-scroll 26s linear infinite;
  }

  .ticker-group {
    display: flex;
    align-items: center;
    gap: 52px;
    padding-right: 52px;
    flex-shrink: 0;
  }

  .ticker-entry {
    display: inline-flex;
    align-items: center;
    gap: 12px;
    flex-shrink: 0;
  }

  .color-bar {
    width: 4px;
    height: 34px;
    border-radius: 2px;
    background: var(--stock-color);
    box-shadow: 0 0 10px var(--stock-color);
  }

  .stock-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 36px;
    height: 36px;
    flex-shrink: 0;
  }

  .stock-icon :global(svg) {
    width: 100% !important;
    height: 100% !important;
    margin: 0 !important;
    display: block;
    overflow: visible;
  }

  .symbol {
    font-size: 24px;
    color: var(--stock-color);
    letter-spacing: 0.04em;
    text-shadow: 0 0 12px color-mix(in srgb, var(--stock-color) 45%, transparent);
  }

  .price-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 12px;
    border-radius: 8px;
    font-size: 26px;
    font-variant-numeric: tabular-nums;
    line-height: 1;
  }

  .price-chip.up {
    color: #4ade80;
    background: rgba(34, 197, 94, 0.16);
    border: 1px solid rgba(74, 222, 128, 0.35);
  }

  .price-chip.down {
    color: #ff5c5c;
    background: rgba(239, 68, 68, 0.16);
    border: 1px solid rgba(255, 92, 92, 0.35);
  }

  .arrow {
    font-size: 17px;
  }

  @keyframes ticker-scroll {
    from {
      transform: translate3d(0, 0, 0);
    }
    to {
      transform: translate3d(-50%, 0, 0);
    }
  }
</style>
