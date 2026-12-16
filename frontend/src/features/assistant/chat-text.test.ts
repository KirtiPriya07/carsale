import { describe, expect, it } from "vitest";

import { cleanReply, mentionsCar } from "./chat-text";

const cars = [{ id: "V059", make: "BMW", model: "i4" }];

describe("chat text", () => {
  it("removes internal tags and vehicle ids", () => {
    expect(cleanReply("[screen] I can see the BMW i4 (V059).", cars)).toBe("I can see the BMW i4.");
    expect(cleanReply("Consider V063, a grey Lexus. V059 is quick.", cars)).toBe("Consider a grey Lexus. the BMW i4 is quick.");
  });

  it("notices talk about a car on screen", () => {
    expect(mentionsCar("a BMW i4 electric", cars)).toBe(true);
    expect(mentionsCar("What is your budget?", cars)).toBe(false);
  });
});
