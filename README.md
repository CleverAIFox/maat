# maat

서울시 조례와 상위법령 사이의 불일치를 찾아 근거와 함께 보여 주는 도구

## 설치

```sh
gh repo clone CleverAIFox/maat
cd maat
just setup
```

## 사용법

| 명령 | 하는 일 |
| --- | --- |
| `just check` | 커밋 전 검사 전체 실행 |
| `just ship "docs: 무엇을 했나"` | 브랜치 생성 → 커밋 → PR → CI 통과 시 자동 병합 |
| `just sync` | 병합 뒤 main 최신화, 지워진 브랜치 정리 |

main에는 직접 푸시할 수 없다. 모든 변경은 PR과 CI를 거친다.

## 기여

규칙은 [AGENTS.md](AGENTS.md)와 [docs/guides](docs/guides)에 있다.

## 라이선스

[MIT](LICENSE)
