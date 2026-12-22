import telnetlib

# Địa chỉ IP và cổng của máy Linux
HOST = '192.168.0.100'
PORT = 23

# Kết nối tới máy Linux qua Telnet
tn = telnetlib.Telnet(HOST, PORT)

# Đăng nhập (nếu cần thiết)
tn.read_until(b'login: ')
tn.write(b'your_username\n')
tn.read_until(b'Password: ')
tn.write(b'your_password\n')

# Gửi lệnh ls
tn.read_until(b'$ ')  # Đợi prompt hiển thị (dấu $ thường là prompt của người dùng)
tn.write(b'ls\n')

# Đọc và hiển thị kết quả
output = tn.read_until(b'$ ').decode()
print(output)

# Đóng kết nối
tn.close()
