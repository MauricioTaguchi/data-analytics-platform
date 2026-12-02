import { parseCsvText } from "./data-utils";
import sourceCsv from "./samples/sales-replay.csv?raw";

export const SALES_REPLAY_ROWS = parseCsvText(sourceCsv);
