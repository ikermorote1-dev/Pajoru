/**
 * Rigid orientation for the 3-D network: rotate a layout so its directions of largest spread lie in the
 * screen plane (x, then y) and the smallest along the view axis. A rotation preserves every distance, so
 * the layout's fidelity (its stress) is unchanged; only the default viewpoint improves.
 */

export type Mat3 = [[number, number, number], [number, number, number], [number, number, number]];

const identity = (): Mat3 => [[1, 0, 0], [0, 1, 0], [0, 0, 1]];

function mul(a: Mat3, b: Mat3): Mat3 {
  const out = identity();
  for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) out[i][j] = a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j];
  return out;
}

function transpose(a: Mat3): Mat3 {
  return [[a[0][0], a[1][0], a[2][0]], [a[0][1], a[1][1], a[2][1]], [a[0][2], a[1][2], a[2][2]]];
}

/** Eigen-decomposition of a symmetric 3×3 matrix by cyclic Jacobi rotations; values sorted descending. */
export function symmetricEigen3(m: Mat3): { values: [number, number, number]; vectors: [number[], number[], number[]] } {
  let a: Mat3 = [[...m[0]], [...m[1]], [...m[2]]] as Mat3;
  let v = identity();
  for (let sweep = 0; sweep < 50; sweep++) {
    const off = a[0][1] ** 2 + a[0][2] ** 2 + a[1][2] ** 2;
    if (off < 1e-24) break;
    for (const [p, q] of [[0, 1], [0, 2], [1, 2]] as const) {
      if (Math.abs(a[p][q]) < 1e-15) continue;
      const theta = (a[q][q] - a[p][p]) / (2 * a[p][q]);
      const t = (theta >= 0 ? 1 : -1) / (Math.abs(theta) + Math.sqrt(theta * theta + 1));
      const c = 1 / Math.sqrt(t * t + 1);
      const s = t * c;
      const r = identity();
      r[p][p] = c; r[q][q] = c; r[p][q] = s; r[q][p] = -s;
      a = mul(transpose(r), mul(a, r));
      v = mul(v, r);
    }
  }
  const order = [0, 1, 2].sort((i, j) => a[j][j] - a[i][i]);
  const values = order.map((i) => a[i][i]) as [number, number, number];
  const vectors = order.map((i) => [v[0][i], v[1][i], v[2][i]]) as [number[], number[], number[]];
  return { values, vectors };
}

/**
 * Rotation (rows = new x, y, z axes) that maps centred points onto their principal axes.
 * The third axis is the cross product of the first two, so the result is a proper rotation (det = +1).
 */
export function principalRotation(points: Array<[number, number, number]>): Mat3 {
  if (points.length < 3) return identity();
  const n = points.length;
  const c = [0, 1, 2].map((k) => points.reduce((s, p) => s + p[k], 0) / n);
  const cov = identity();
  for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) cov[i][j] = points.reduce((s, p) => s + (p[i] - c[i]) * (p[j] - c[j]), 0) / n;
  const { vectors } = symmetricEigen3(cov);
  const [e1, e2] = vectors;
  const e3 = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]];
  return [[e1[0], e1[1], e1[2]], [e2[0], e2[1], e2[2]], [e3[0], e3[1], e3[2]]];
}

export function rotate(r: Mat3, p: [number, number, number]): [number, number, number] {
  return [
    r[0][0] * p[0] + r[0][1] * p[1] + r[0][2] * p[2],
    r[1][0] * p[0] + r[1][1] * p[1] + r[1][2] * p[2],
    r[2][0] * p[0] + r[2][1] * p[1] + r[2][2] * p[2],
  ];
}
