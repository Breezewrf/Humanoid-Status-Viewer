import assert from "node:assert/strict";
import test from "node:test";
import * as THREE from "three";
import { TransformTree, yawFromQuaternion } from "../src/scene_math.js";

test("resolves TF chains in both directions", () => {
  const tree = new TransformTree();
  tree.update([
    { parent: "map", child: "odom", translation: [1, 0, 0], rotation: [0, 0, 0, 1] },
    { parent: "odom", child: "base_link", translation: [0, 2, 0], rotation: [0, 0, 0, 1] },
  ]);
  const mapFromBase = new THREE.Vector3().applyMatrix4(tree.fromFixed("base_link", "map"));
  const baseFromMap = new THREE.Vector3().applyMatrix4(tree.fromFixed("map", "base_link"));
  assert.deepEqual(mapFromBase.toArray(), [1, 2, 0]);
  assert.deepEqual(baseFromMap.toArray(), [-1, -2, 0]);
});

test("extracts navigation yaw", () => {
  const half = Math.sqrt(.5);
  assert.ok(Math.abs(yawFromQuaternion([0, 0, half, half]) - Math.PI / 2) < 1e-9);
});
