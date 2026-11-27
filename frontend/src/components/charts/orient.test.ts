import { describe, expect, it } from "vitest";
import { type Mat3, principalRotation, rotate, symmetricEigen3 } from "./orient";

const dot = (a: number[], b: number[]) => a.reduce((s, x, i) => s + x * b[i], 0);

describe("symmetricEigen3", () => {
  it("diagonalises a symmetric matrix (A v = λ v, orthonormal vectors, sorted values)", () => {
    const m: Mat3 = [[4, 1, 0.5], [1, 3, 0.2], [0.5, 0.2, 1]];
    const { values, vectors } = symmetricEigen3(m);
    expect(values[0]).toBeGreaterThanOrEqual(values[1]);
    expect(values[1]).toBeGreaterThanOrEqual(values[2]);
    expect(values.reduce((s, x) => s + x, 0)).toBeCloseTo(8, 10); // trace is preserved
    vectors.forEach((v, i) => {
      const av = m.map((row) => dot(row, v));
      av.forEach((x, k) => expect(x).toBeCloseTo(values[i] * v[k], 9));
      vectors.forEach((w, j) => expect(dot(v, w)).toBeCloseTo(i === j ? 1 : 0, 9));
    });
  });
});

describe("principalRotation", () => {
  it("puts the direction of largest spread on x and preserves distances", () => {
    const dir = [1, 2, 2].map((x) => x / 3); // unit vector
    const pts: Array<[number, number, number]> = [];
    for (let i = -5; i <= 5; i++) pts.push([dir[0] * i + 0.01 * (i % 2), dir[1] * i, dir[2] * i - 0.01 * (i % 3)]);
    pts.push([0.3, -0.2, 0.1]);
    const r = principalRotation(pts);
    expect(Math.abs(dot(r[0], dir))).toBeCloseTo(1, 3);
    const det = dot(r[0], [r[1][1] * r[2][2] - r[1][2] * r[2][1], r[1][2] * r[2][0] - r[1][0] * r[2][2], r[1][0] * r[2][1] - r[1][1] * r[2][0]]);
    expect(det).toBeCloseTo(1, 9); // proper rotation, no reflection
    const a = rotate(r, pts[0]);
    const b = rotate(r, pts[7]);
    expect(Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2])).toBeCloseTo(Math.hypot(pts[0][0] - pts[7][0], pts[0][1] - pts[7][1], pts[0][2] - pts[7][2]), 9);
  });
});
