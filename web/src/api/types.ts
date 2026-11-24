// 跨端类型契约（P3-01）。
//
// 唯一来源：src/server/contracts（pydantic v2 模型）→ scripts/gen_web_contract.py
// → contract.gen.ts。本文件只做再导出，**禁止**在这里手写 interface：手改会被
// tests/test_contracts.py 的产物一致性检查判为漂移。
export * from './contract.gen'
