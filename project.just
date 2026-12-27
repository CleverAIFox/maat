# 이 저장소만의 레시피. justfile이 import? 'project.just'로 불러온다.

# 판례 원문을 받고 EDA 숫자와 라벨링 표를 만든다(scripts/prec_eda.py). OC 키는 키체인 law-oc에서
prec dir="data/prec":
    python3 scripts/keychain.py run python3 scripts/prec_eda.py "{{dir}}"
