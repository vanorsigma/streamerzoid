export interface Snowflake {
  x: number;
  y: number;
  vx: number;
  vy: number;
}

export function advanceSnowflake(
  flake: Snowflake,
  deltaTime: number,
  screenHeight: number
): boolean {
  flake.x += flake.vx * deltaTime;
  flake.y += flake.vy * deltaTime;
  return flake.y < screenHeight;
}
