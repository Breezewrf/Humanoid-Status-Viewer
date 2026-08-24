import * as THREE from "three";

export function yawFromQuaternion(q) {
  return Math.atan2(2 * (q[3] * q[2] + q[0] * q[1]), 1 - 2 * (q[1] ** 2 + q[2] ** 2));
}

export class TransformTree {
  constructor() { this.edges = new Map(); }

  update(items) {
    for (const item of items) {
      const matrix = new THREE.Matrix4().compose(
        new THREE.Vector3().fromArray(item.translation),
        new THREE.Quaternion().fromArray(item.rotation),
        new THREE.Vector3(1, 1, 1),
      );
      this.edges.set(item.child.replace(/^\//, ""), {
        parent: item.parent.replace(/^\//, ""), matrix,
      });
    }
  }

  fromFixed(frame, fixed = "map") {
    const source = frame.replace(/^\//, ""), target = fixed.replace(/^\//, "");
    const queue = [{ frame: source, transform: new THREE.Matrix4() }], seen = new Set();
    while (queue.length) {
      const current = queue.shift();
      if (current.frame === target) return current.transform;
      if (seen.has(current.frame)) continue;
      seen.add(current.frame);
      const upward = this.edges.get(current.frame);
      if (upward && !seen.has(upward.parent)) {
        queue.push({ frame: upward.parent, transform: upward.matrix.clone().multiply(current.transform) });
      }
      for (const [child, edge] of this.edges) {
        if (edge.parent === current.frame && !seen.has(child)) {
          queue.push({ frame: child, transform: edge.matrix.clone().invert().multiply(current.transform) });
        }
      }
    }
    return null;
  }
}
