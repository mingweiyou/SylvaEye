import { expect, test } from "vitest";
import { captionBox } from "./atlas";

test("captions avoid nearby markers, earlier labels and the canvas edge", () => {
  for (const [x,y] of [[650,670], [0,0], [960,960], [0,960], [960,0]]) {
    const occupied = [{left:x-15, top:y-15, width:30, height:30}];
    for (const offset of [[20,-52],[14,12],[14,10],[-44,-55]] as [number,number][]) {
      const box = captionBox([x,y],108,36,offset,occupied,[960,960]);
      expect(box.left).toBeGreaterThanOrEqual(0);
      expect(box.top).toBeGreaterThanOrEqual(0);
      expect(box.left + box.width).toBeLessThanOrEqual(960);
      expect(box.top + box.height).toBeLessThanOrEqual(960);
      for (const other of occupied) {
        expect(box.left >= other.left + other.width || box.left + box.width <= other.left ||
          box.top >= other.top + other.height || box.top + box.height <= other.top).toBe(true);
      }
      occupied.push(box);
    }
  }
});
