import { makeAnimatedSprite, fetchAnimatedTextures, random, contrastColorFor } from '$lib/utils';
import {
  Application,
  Assets,
  CanvasSource,
  Container,
  Graphics,
  Sprite,
  Text,
  TextStyle,
  Ticker,
  Texture
} from 'pixi.js';
import { LRUCache } from '$lib/LRUcache';
import { getFontUrl, getUserFontStyle } from '$lib/api/font';
import type { BulletEffect } from '$lib/bus/messages';
import { isImageBulletPart, isTextBulletPart, type BulletPart } from './parsing-core';
import { advanceSnowflake, type Snowflake } from './snow';

const PADDING = 5;
const CACHE_SIZE = 30;
const BADGE_SIZE = 28;
const BADGE_GAP = 4;
const GIGANTIFY_SCALE = 20;
const SNOW_TEXTURE_SIZE = 32;
const MAX_SNOW_PARTICLES = 500;
// Speeds are in pixels per 60fps ticker unit (Pixi deltaTime).
const SNOW_EMIT_INTERVAL = 8;
const SNOW_MIN_FALL_SPEED = 2;
const SNOW_FALL_SPEED_RANGE = 2;
const SNOW_DRIFT_SPEED = 0.5;

interface BulletProperties {
  element: Container;
  rate: number;
  snowAccumulator: number;
}

interface SnowParticle extends Snowflake {
  sprite: Sprite;
}

export interface BulletOptions {
  userName: string;
  displayName: string | null;
  parts: BulletPart[];
  color?: string;
  badgeUrls?: string[];
  kiki?: { kamoji: string; emoji: string } | null;
  effect?: BulletEffect;
}

export abstract class BulletLayer {
  protected app: Application;
  private bulletProperties: BulletProperties[] = [];
  private gifCache = new LRUCache<Texture[]>(CACHE_SIZE);
  private fontCache = new LRUCache<string>(CACHE_SIZE);
  private fontStyleCache = new LRUCache<{ weight: 'normal' | 'bold'; italic: 'normal' | 'italic' }>(
    CACHE_SIZE
  );
  private badgeTextureCache = new LRUCache<Texture>(CACHE_SIZE);
  private snowLayer = new Container();
  private snowParticles: SnowParticle[] = [];
  private snowTexture: Texture | null = null;
  private snowEnabled = false;
  private readonly onTick = (time: Ticker) => this.drawFrameLoop(time);

  constructor(app: Application) {
    this.app = app;
    this.app.stage.addChildAt(this.snowLayer, 0);
    this.app.ticker.add(this.onTick);
  }

  protected addBullet(element: Container, rate: number) {
    this.bulletProperties.push({ element, rate, snowAccumulator: 0 });
  }

  private removeBullet(bullet: BulletProperties) {
    bullet.element.removeFromParent();
    this.bulletProperties = this.bulletProperties.filter((thing) => thing !== bullet);
  }

  private clearSnow(): void {
    for (const particle of this.snowParticles) {
      particle.sprite.destroy();
    }
    this.snowParticles = [];
  }

  setSnowEnabled(enabled: boolean): void {
    this.snowEnabled = enabled && !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (!this.snowEnabled) this.clearSnow();
  }

  deleteAllBullets(): void {
    for (const bulletProp of this.bulletProperties) {
      bulletProp.element.removeFromParent();
    }
    this.bulletProperties = [];
    this.clearSnow();
  }

  destroy(): void {
    this.app.ticker.remove(this.onTick);
    this.deleteAllBullets();
    this.snowLayer.destroy({ children: true });
    this.snowTexture?.destroy(true);
    this.snowTexture = null;
  }

  private getSnowTexture(): Texture {
    if (this.snowTexture) return this.snowTexture;

    const canvas = document.createElement('canvas');
    canvas.width = SNOW_TEXTURE_SIZE;
    canvas.height = SNOW_TEXTURE_SIZE;
    const ctx = canvas.getContext('2d')!;
    const center = SNOW_TEXTURE_SIZE / 2;
    ctx.fillStyle = 'rgb(255, 255, 255)';
    ctx.beginPath();
    ctx.arc(center, center, center, 0, Math.PI * 2);
    ctx.fill();

    const source = new CanvasSource({ resource: canvas, scaleMode: 'linear' });
    this.snowTexture = new Texture({ source });
    return this.snowTexture;
  }

  private spawnSnowParticle(bullet: BulletProperties): void {
    if (this.snowParticles.length >= MAX_SNOW_PARTICLES) return;

    const { minX, minY, width, height } = bullet.element.getBounds();
    const { width: screenWidth, height: screenHeight } = this.app.screen;
    const x = Math.min(Math.max(minX + random() * width, 0), screenWidth);
    const y = Math.min(Math.max(minY + random() * height, 0), screenHeight);

    const sprite = new Sprite(this.getSnowTexture());
    sprite.anchor.set(0.5);
    const size = 8 + random() * 10;
    sprite.width = size;
    sprite.height = size;
    sprite.alpha = 0.5 + random() * 0.5;
    sprite.position.set(x, y);
    this.snowLayer.addChild(sprite);

    this.snowParticles.push({
      sprite,
      x,
      y,
      vx: (random() - 0.5) * SNOW_DRIFT_SPEED,
      vy: SNOW_MIN_FALL_SPEED + random() * SNOW_FALL_SPEED_RANGE
    });
  }

  private updateSnow(deltaTime: number): void {
    if (this.snowParticles.length === 0) return;
    const screenHeight = this.app.screen.height;
    this.snowParticles = this.snowParticles.filter((particle) => {
      if (advanceSnowflake(particle, deltaTime, screenHeight)) {
        particle.sprite.position.set(particle.x, particle.y);
        return true;
      }
      particle.sprite.destroy();
      return false;
    });
  }

  private drawFrameLoop(time: Ticker): void {
    if (this.snowEnabled) {
      this.updateSnow(time.deltaTime);
    }

    for (const bulletProp of this.bulletProperties) {
      const offset = time.deltaTime * bulletProp.rate * 0.5;

      bulletProp.element.x -= offset;

      if (bulletProp.element.x <= -bulletProp.element.width) {
        this.removeBullet(bulletProp);
        continue;
      }

      if (this.snowEnabled) {
        bulletProp.snowAccumulator += time.deltaTime;
        while (bulletProp.snowAccumulator >= SNOW_EMIT_INTERVAL) {
          bulletProp.snowAccumulator -= SNOW_EMIT_INTERVAL;
          this.spawnSnowParticle(bulletProp);
        }
      }
    }
  }

  private async resolveUserFontFamily(userName: string): Promise<string> {
    const cached = this.fontCache.get(userName);
    if (cached !== null) return cached;

    // fire and forget: load the font and cache it, use 'Arial' for this message
    const loadPromise = this.loadUserFont(userName);
    await Promise.race([loadPromise, new Promise((resolve) => setTimeout(resolve, 50))]);

    // re-check the cache in case the load completed fast
    const after = this.fontCache.get(userName);
    if (after !== null) return after;
    return 'Arial';
  }

  private async loadUserFont(userName: string): Promise<void> {
    let family = 'Arial';
    try {
      family = `font-user-${userName}`;
      const face = new FontFace(family, `url(${getFontUrl(userName)})`);
      await face.load();
      document.fonts.add(face);
    } catch {
      family = 'Arial';
    }

    this.fontCache.put(userName, family);
  }

  invalidateUserFont(userName: string): void {
    this.fontCache.delete(userName);
    this.fontStyleCache.delete(userName);
    const family = `font-user-${userName}`;
    for (const face of document.fonts) {
      if (face.family === family) {
        document.fonts.delete(face);
        break;
      }
    }
  }

  private async resolveUserFontStyle(
    userName: string
  ): Promise<{ weight: 'normal' | 'bold'; italic: 'normal' | 'italic' }> {
    const cached = this.fontStyleCache.get(userName);
    if (cached !== null) return cached;

    let style: { weight: string; italic: number } | null = null;
    try {
      style = await getUserFontStyle(userName);
    } catch {
      style = null;
    }

    const result = {
      weight: style?.weight === 'bold' ? ('bold' as const) : ('normal' as const),
      italic: style?.italic ? ('italic' as const) : ('normal' as const)
    };
    this.fontStyleCache.put(userName, result);
    return result;
  }

  async spawnBullet({
    userName,
    displayName,
    parts,
    color = '#D3D3D3',
    badgeUrls = [],
    kiki = null,
    effect
  }: BulletOptions): Promise<void> {
    const selectedFamily = await this.resolveUserFontFamily(userName);
    const selectedStyle = await this.resolveUserFontStyle(userName);

    const { width, height } = this.app.screen;
    const rate = Math.max(random(), 0.25) * (1000 / 60);

    const fillColor = color || '#D3D3D3';
    const strokeColor = contrastColorFor(fillColor);

    let x = 0;
    const spawnHeight = effect === 'gigantify' ? height / GIGANTIFY_SCALE : height;
    const y = random() * Math.max(0, spawnHeight - 50);

    const container = new Container();

    let nameX = 0;

    if (badgeUrls.length > 0) {
      for (const url of badgeUrls) {
        let texture = this.badgeTextureCache.get(url);
        if (!texture) {
          let loaded: Texture | null = null;
          try {
            loaded = (await Assets.load({
              src: url,
              loadParser: 'loadTextures'
            })) as Texture | null;
          } catch (err) {
            console.warn('Failed to load badge', url, err);
            continue;
          }
          if (!loaded) continue;
          texture = loaded;
          this.badgeTextureCache.put(url, loaded);
        }

        const badge = new Sprite(texture);
        badge.height = BADGE_SIZE;
        badge.width = (texture.width / texture.height) * BADGE_SIZE;
        badge.x = nameX;
        badge.y = y - 24 - (BADGE_SIZE - 24) / 2;
        nameX += badge.width + BADGE_GAP;
        container.addChild(badge);
      }
    }

    if (displayName) {
      const displayNameText = new Text({
        text: displayName,
        style: {
          fontFamily: selectedFamily,
          fontSize: 24,
          fill: fillColor,
          stroke: { color: strokeColor, width: 2 },
          fontWeight: selectedStyle.weight,
          fontStyle: selectedStyle.italic
        }
      });

      displayNameText.x = nameX;
      displayNameText.y = y - 24;
      container.addChild(displayNameText);
    }

    if (kiki) {
      const kikiText = new Text({
        text: `${kiki.kamoji} ${kiki.emoji}`,
        style: new TextStyle({
          fontFamily: selectedFamily,
          fontSize: 24,
          fill: 'pink'
        })
      });

      kikiText.x = 0;
      kikiText.y = y + 40;
      container.addChild(kikiText);
    }

    for (const part of parts) {
      if (isImageBulletPart(part)) {
        const url = `https:${part.imgsrc.replace('https:', '')}`;
        let partGifTextures = this.gifCache.get(url);
        if (!partGifTextures) {
          try {
            partGifTextures = await fetchAnimatedTextures(url);
            this.gifCache.put(url, partGifTextures);
          } catch (err) {
            console.warn('Failed to load chat image', url, err);
            continue;
          }
        }

        const partGif = makeAnimatedSprite(partGifTextures);
        if (!partGif) continue;

        partGif.scale.set(0.3);
        partGif.x = PADDING + x;
        partGif.y = y;

        x += partGif.width + PADDING;
        container.addChild(partGif);
      }

      if (isTextBulletPart(part)) {
        const textStyle: TextStyle = new TextStyle({
          fontFamily: selectedFamily,
          fontSize: 48,
          fill: fillColor,
          stroke: { color: strokeColor, width: 2 },
          fontWeight: selectedStyle.weight,
          fontStyle: selectedStyle.italic
        });

        const partText = new Text({ text: part.text, style: textStyle });

        partText.x = x;
        partText.y = y;

        x += partText.width;
        container.addChild(partText);
      }
    }

    if (effect === 'messageEffect') {
      const bounds = container.getLocalBounds();
      const pad = PADDING * 2;
      const background = new Graphics()
        .roundRect(
          bounds.minX - pad,
          bounds.minY - pad,
          bounds.width + pad * 2,
          bounds.height + pad * 2,
          12
        )
        .fill({ color: '#ffff00', alpha: 0.5 })
        .stroke({ color: '#ffd700', width: 4 });
      container.addChildAt(background, 0);
    }

    if (effect === 'gigantify') {
      container.scale.set(GIGANTIFY_SCALE);
    }

    container.x = width;
    this.app.stage.addChild(container);
    this.addBullet(container, rate);
  }
}
