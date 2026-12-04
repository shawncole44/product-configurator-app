// Rule model produced by tools/import_workbooks.py from the Excel dependency workbooks.

export type CharType = "Choose One" | "Choose Any";
export type ChoiceType = "Choice" | "Number" | "Text" | "Date";

export interface Choice {
  id: string;
  sapCode: string;
  row: number;
  type: ChoiceType;
  print: boolean;
  description: string;
  tip: string;
  sapDescription: string;
  askIf: string[]; // referenced IDs, lower-cased
  askIfRaw: string;
  and: boolean;
  not: boolean;
  prices: number[]; // per region: >0 price, 0 none/INFO, -1 RFQ
  priceNa: boolean[];
  priceBlank: boolean[];
  descFile: string;
  noteFile: string;
}

export interface Characteristic {
  id: string;
  sapCode: string;
  row: number;
  type: CharType;
  print: boolean;
  question: string;
  tip: string;
  choices: Choice[];
}

export interface Region {
  index: number;
  name: string;
  currency: string;
}

export interface ProductModel {
  product: string;
  sourceFile: string;
  managerName: string;
  effectiveStart: string | null;
  effectiveEnd: string | null;
  regions: Region[];
  errors: string[];
  warnings: string[];
  regionErrors: Record<string, string[]>;
  characteristics: Characteristic[];
}

export interface ProductIndexEntry {
  product: string;
  file: string;
  questions: number;
  choices: number;
  effectiveStart: string | null;
  effectiveEnd: string | null;
  regions: string[];
}

/** One answer entry: [choice reference, value]. Value is a quantity, text or ISO date, or null. */
export type Entry = [string, string | number | null];
/** Answers in the order given: [question id, entries]. */
export type Answers = [string, Entry[]][];
