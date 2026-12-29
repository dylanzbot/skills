import { pathToFileURL } from "node:url";

const [modulePath, functionName, argumentsJson] = process.argv.slice(2);
const moduleUrl = pathToFileURL(modulePath).href;
const loaded = await import(moduleUrl);
const target = loaded[functionName];
if (typeof target !== "function") {
  throw new Error(`missing exported function: ${functionName}`);
}
const args = JSON.parse(argumentsJson || "[]");
const result = await target(...args);
process.stdout.write(JSON.stringify(result === undefined ? null : result));
