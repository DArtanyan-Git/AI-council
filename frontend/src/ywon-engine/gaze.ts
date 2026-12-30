// Взгляд цепочкой: глаза → голова → грудь, у каждого звена своя скорость. Глаза (на экране-визоре) догоняют цель почти
// сразу, голова — за долю секунды, грудь — лениво. Так взгляд «ведёт» тело, а не поворачивает его целиком.
// Чистая математика: цель — точка в долях окна (−1…1, x вправо, y вверх); результат — углы звеньев.
import { damp } from './smooth.ts';

export interface GazeAngles {
  /** Смещение глаз по визору, −1…1 (x вправо, y вверх). */
  eye: { x: number; y: number };
  /** Поворот головы: рыскание и тангаж, рад. */
  head: { yaw: number; pitch: number };
  /** Поворот груди: рыскание и тангаж, рад. */
  chest: { yaw: number; pitch: number };
}

export const GAZE_TUNE = {
  /** Скорости звеньев, 1/с. */
  eyeLambda: 20, headLambda: 6, chestLambda: 2.2,
  /** Полный размах цели (−1…1): голова и грудь, рад. */
  headYaw: 0.55, headPitch: 0.3, chestYaw: 0.14, chestPitch: 0.07,
  /** Грудь включается, когда цель дальше этой доли от центра (мелкие движения глаз и головы её не трогают). */
  chestDead: 0.25,
};

export class GazeChain {
  readonly eye = { x: 0, y: 0 };
  readonly head = { yaw: 0, pitch: 0 };
  readonly chest = { yaw: 0, pitch: 0 };

  update(dt: number, target: { x: number; y: number } | null): GazeAngles {
    const T = GAZE_TUNE;
    const tx = target ? Math.max(-1, Math.min(1, target.x)) : 0, ty = target ? Math.max(-1, Math.min(1, target.y)) : 0;
    this.eye.x = damp(this.eye.x, tx, T.eyeLambda, dt); this.eye.y = damp(this.eye.y, ty, T.eyeLambda, dt);
    // голова идёт за целью, но глаза уже «ушли» вперёд: это и даёт запаздывание звеньев
    const hx = damp(this.head.yaw / T.headYaw, tx, T.headLambda, dt), hy = damp(this.head.pitch / T.headPitch, ty, T.headLambda, dt);
    this.head.yaw = hx * T.headYaw; this.head.pitch = hy * T.headPitch;
    const dead = (v: number) => Math.sign(v) * Math.max(0, Math.abs(v) - T.chestDead) / (1 - T.chestDead);
    const cx = damp(this.chest.yaw / T.chestYaw, dead(tx), T.chestLambda, dt), cy = damp(this.chest.pitch / T.chestPitch, dead(ty), T.chestLambda, dt);
    this.chest.yaw = cx * T.chestYaw; this.chest.pitch = cy * T.chestPitch;
    return { eye: this.eye, head: this.head, chest: this.chest };
  }
}
