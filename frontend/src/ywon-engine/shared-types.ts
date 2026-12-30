// Verbatim type definitions imported by @ywon/character-engine from @ywon/shared.

export const CHARACTER_STATES = [
  'idle', 'listening', 'thinking', 'speaking', 'working', 'waiting-confirm', 'error', 'sleeping',
] as const;
export type CharacterState = (typeof CHARACTER_STATES)[number];

export const CHARACTER_EVENTS = ['success', 'wave', 'point_left', 'point_right', 'point_up', 'point_down'] as const;
export type CharacterEvent = (typeof CHARACTER_EVENTS)[number];

export type SkinV3 = [number, number, number];
export type SkinShape = 'sphere' | 'box' | 'cone' | 'cylinder' | 'torus';

export interface SkinZone {
  bones: string[];
  color: string;
}

export interface SkinAccessory {
  id: string;
  shape: SkinShape;
  bone: string;
  at: SkinV3;
  size: SkinV3;
  rotate?: SkinV3;
  color: string;
  metalness?: number;
  roughness?: number;
  glow?: number;
  mirror?: boolean;
}

export interface SkinRecipe {
  schema: number;
  id: string;
  name: string;
  tagline: string;
  glow: string;
  body: {
    color?: string;
    roughness?: number;
    metalness?: number;
    zones?: SkinZone[];
  };
  proportions?: { bone: string; scale: SkinV3; except?: string[] }[];
  accessories?: SkinAccessory[];
}

export interface RigTune {
  attachments?: Partial<Record<'head' | 'neck' | 'shoulder', { scale?: number; offset?: [number, number, number] }>>;
  pose_limits?: Partial<{ hand_radius: number; forearm_radius: number; elbow_radius: number; margin: number; tip_reach: number }>;
  mouth?: { at: [number, number, number]; size: [number, number, number]; color?: string; nod?: number };
}
