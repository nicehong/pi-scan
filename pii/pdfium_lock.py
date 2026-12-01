"""PDFium 동시 사용 막기 (D-75).

PDFium(pypdfium2)은 여러 스레드에서 동시에 부르면 안 된다. 검사(작업자 1개일 때는 같은 프로세스의 검사 스레드)와
[검출 값 보기]·요약 보고서 PDF 만들기가 같은 프로세스에서 겹칠 수 있으므로, PDFium 을 부르는 짧은 구간만 이 잠금으로 감싼다.
글자 인식처럼 오래 걸리는 일은 잠금 밖에서 한다(다른 쪽이 오래 기다리지 않게).
"""
import threading

PDFIUM_LOCK = threading.RLock()
