#include <Wire.h>                     // 包含Wire(I2C)通讯库 Include Wire library
#include <IRremote.hpp>               // 包含IRremote库 Include IRremote library
#include <Adafruit_NeoPixel.h>        // 包含Adafruit NeoPixel库 Include Adafruit NeoPixel library
#include <Adafruit_PWMServoDriver.h>  // 包含Adafruit PWMServoDriver库 Include Adafruit PWMServoDriver library

// 定义红外接收引脚 Define IR receiver pins
#define IR_RECEIVE_PIN A3

// 定义电机控制引脚 Define motor control pins
#define Motor_L1_F_PIN 11  // 控制小车左前方电机前进 Control the motor on the left front of the car
#define Motor_L1_B_PIN 10  // 控制小车左前方电机后退 Control the motor back on the left front of the car
#define Motor_L2_F_PIN 8   // 控制小车左后方电机前进 Control car left rear motor forward
#define Motor_L2_B_PIN 9   // 控制小车左后方电机后退 Control the car left rear motor back
#define Motor_R1_F_PIN 13  // 控制小车右前方电机前进 Control the right front motor of the car to move forward
#define Motor_R1_B_PIN 12  // 控制小车右前方电机后退 Control the motor back on the right front of the car
#define Motor_R2_F_PIN 14  // 控制小车右后方电机前进 Control car right rear motor forward
#define Motor_R2_B_PIN 15  // 控制小车右后方电机后退 Control car right rear motor back

// 控制LOGO对应的LED引脚 Control LED pins
#define LED_PIN 7

// 定义底层驱动芯片参数 Bottom-layer driver chip related parameters
#define Bottom_Layer_Driver_ADDR 0x40

// 定义PWM频率 Define PWM frequency
#define PWM_FREQUENCY 50

// 定义RGB控制引脚和数量 Define RGB control pins and quantity
#define RGB_PIN 6
#define RGB_NUM 1

// 定义蜂鸣器控制引脚 Define BUZZER control pins
#define BUZZER_PIN 10

// 定义按键引脚和控制状态 Define pin and key(button) states
#define KEY_PIN 7
#define Press_KEY 0
#define Release_KEY 1

// 定义舵机相关参数 Define servo related parameters
#define SERVO_MIN_PULSE_WIDTH 500
#define SERVO_MAX_PULSE_WIDTH 2500
#define SERVO_PULSE_WIDTH_CYCLE 20000
#define SERVO_MIN_ANGLE 0
#define SERVO_MAX_ANGLE 180

// 定义舵机控制引脚 Define the servos control pin
#define Servo1_PIN 0
#define Servo2_PIN 1
#define Servo3_PIN 2
#define Servo4_PIN 3

unsigned int uCurCarState = 0;
unsigned int uPreCarState = 0;
unsigned int uCurServoAngle = 90;
unsigned int uPreServoAngle = 0;

// 定义数据，如数组，标志位等 Define data such as arrays, flag bits, etc
#define BUFFER_SIZE 20
volatile uint8_t Rx_Index = 0;
volatile uint8_t Data_Flag = 0;
char* Data_Array[BUFFER_SIZE];
char Data_Servo[BUFFER_SIZE];

int DataArraySize = 0;

// 定义红外键值对应的红外数据 Define the value corresponding to the infrared remote control key
const uint8_t Power = 0x00;
const uint8_t RGB_Light = 0x40;
const uint8_t Buzzer = 0xA0;
const uint8_t CarForward = 0x80;
const uint8_t CarBackward = 0x90;
const uint8_t CarLeft = 0x20;
const uint8_t CarRight = 0x60;
const uint8_t CarLeftSpin = 0x10;
const uint8_t CarRightSpin = 0x50;
const uint8_t Add = 0x30;
const uint8_t Sub = 0x70;
const uint8_t Number_0 = 0xB0;
const uint8_t Number_1 = 0x08;
const uint8_t Number_2 = 0x88;
const uint8_t Number_3 = 0x48;
const uint8_t Number_4 = 0x28;
const uint8_t Number_5 = 0xA8;
const uint8_t Number_6 = 0x68;
const uint8_t Number_7 = 0x18;
const uint8_t Number_8 = 0x98;
const uint8_t Number_9 = 0x58;

int iCarSpeed = 75;
unsigned int uRgbState = 0;
int Car_Mode = 0;
unsigned int KEY_Value = 0;

// 枚举全向小车的常见运动方式 Enumerate the common movement modes of omnidirectional cars
enum OmniDirectionalCar {
  STOP,
  FORWARD,
  BACKWARD,
  LEFT,
  RIGHT,
  LEFT_ROTATE,
  RIGHT_ROTATE,
  LEFT_FORWARD,
  RIGHT_BACKWARD,
  RIGHT_FORWARD,
  LEFT_BACKWARD,
};

// 枚举常见颜色 Enumerate common colors
enum ColorType {
  BLACK,
  RED,
  GREEN,
  BLUE,
  YELLOW,
  MAGENTA,
  CYAN,
  WHITE,
};

// 枚举小车遥控功能模式 Enumerate car mode
enum CarMode {
  WIFI_Control_Car,
  IR_Control_Car,
};

// 创建Adafruit_PWMServoDriver类的实例 Create an instance of the Adafruit_PWMServoDriver class
Adafruit_PWMServoDriver pwm = Adafruit_PWMServoDriver(Bottom_Layer_Driver_ADDR);
// 创建Adafruit_NeoPixel类的实例 Create an instance of the Adafruit_NeoPixel class
Adafruit_NeoPixel RGB = Adafruit_NeoPixel(RGB_NUM, RGB_PIN, NEO_GRB + NEO_KHZ800);

uint8_t getIRValue();                                                                          // 获取红外键值数据 Get infrared key value data
void setRGBColor(ColorType color);                                                             // 设置RGB显示 Set the color of the RGB display
void setCarMove(uint8_t Movement, int Speed);                                                  // 设置小车运动方式和速度 Set the car movement mode and speed
void setMotorSpeed(uint16_t motor_forward_pin, uint16_t motor_backward_pin, int motor_speed);  // 设置单个电机速度 Setting the Motor Speed
void setBuzzerSound();                                                                         // 设置蜂鸣器声音 Set buzzer sound
void setLogoBreath(unsigned int delayTime, unsigned int increment);                            // 设置Logo呼吸效果 Set the Logo breathing effect
void IR_Control(uint8_t IrValue);                                                              // 红外遥控小车 Infrared control car
int getKeyState(uint8_t pin);                                                                  // 获取按键状态 Get key(button) status
char* recData();                                                                               // 接收指定格式的数据 Receives data in the specified format
void splitDataAndSave(char* dataBuffer, char** dataArray, int& dataArraySize);                 // 将数据分离到一个新的数组中 Separate the data into a new array
void parseSerialData(char* dataBuffer);                                                        // 处理后解析串口数据Parse the serial port data after processing
void setServoAngle(uint8_t servoPin, int angle);                                               // 设置舵机旋转角度 Set the servo rotation angle
void WiFi_Control();                                                                           // WiFi遥控小车 WiFi control car function
void set_Car_Mode();                                                                           // 设置小车遥控模式 Set the car remote control mode

void setup() {
  Serial.begin(115200);                                   // 初始化I2C通讯 Initialize I2C communication
  IrReceiver.begin(IR_RECEIVE_PIN, ENABLE_LED_FEEDBACK);  // 初始化红外接收器 Initialize the infrared receiver
  pinMode(BUZZER_PIN, OUTPUT);                            // 设置蜂鸣器引脚输出模式 Set the buzzer pin output mode
  Wire.begin();                                           // 初始化I2C通讯 Initialize I2C communication
  delay(1000);                                            // 如果小车功能异常，可以增加这个延时 If the function is abnormal, you can increase the delay
  pwm.begin();                                            // PWM初始化 Initialize the Pulse Width Modulation (PWM) library
  pwm.setPWMFreq(PWM_FREQUENCY);                          // 设置PWM频率 Set the PWM frequency
  RGB.begin();                                            // 初始化RGB Initialize RGB
  RGB.show();                                             // 刷新RGB显示 Refresh RGB display
  setCarMove(STOP, 0);                                    // 设置小车停止状态 Set the car to stop state
  set_Car_Mode();                                         // 设置小车遥控模式 Set the car remote control mode
  setLogoBreath(10, 25);                                  // 设置Logo呼吸效果 Set the Logo breathing effect
  setRGBColor(BLACK);                                     // 关闭RGB显示 Turn off RGB display
}

void loop() {
  // 根据开机初始化选择的遥控模式进行控制 Control according to the remote control mode selected during boot initialization
  switch (Car_Mode) {
    case WIFI_Control_Car:
      WiFi_Control();
      break;
    case IR_Control_Car:
      IR_Control(getIRValue());
      break;
  }
}

/**
 * @brief 获取红外键值数据 Get infrared key value data
 * @param 无 None
 * @retval 红外键值数据 Infrared key value
 */
uint8_t getIRValue() {
  if (IrReceiver.decode()) {
    uint8_t IR_Value = bitreverseOneByte(IrReceiver.decodedIRData.command);
    // Serial.println(IR_Value, HEX);
    IrReceiver.resume();
    return IR_Value;
  }
  return 0xFF;
}

/**
 * @brief 设置单个电机速度 Setting the Motor Speed
 * @param motor_forward_pin: 控制电机前进引脚 Control the motor forward pin
 * @param motor_backward_pin: 控制电机后退引脚 Control the motor backward pin
 * @param motor_speed: 设置电机速度 Setting the Motor Speed
 * @retval 无 None
 */
void setMotorSpeed(uint16_t motor_forward_pin, uint16_t motor_backward_pin, int motor_speed) {
  motor_speed = map(motor_speed, -255, 255, -4095, 4095);
  if (motor_speed >= 0) {
    pwm.setPWM(motor_forward_pin, 0, motor_speed);
    pwm.setPWM(motor_backward_pin, 0, 0);
  } else if (motor_speed < 0) {
    pwm.setPWM(motor_forward_pin, 0, 0);
    pwm.setPWM(motor_backward_pin, 0, -(motor_speed));
  }
}

/**
 * @brief 设置小车运动方式和速度 Set the car movement mode and speed
 * @param Movement: 小车运动方式 Car movement
 * @param Speed: 小车运动速度 Car speed
 * @retval 无 None
 */
void setCarMove(uint8_t Movement, int Speed) {
  switch (Movement) {
    case STOP:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, 0);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, 0);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, 0);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, 0);
      break;
    case FORWARD:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, Speed);
      break;
    case BACKWARD:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, -Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, -Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, -Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, -Speed);
      break;
    case LEFT:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, -Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, -Speed);
      break;
    case RIGHT:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, -Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, -Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, Speed);
      break;
    case LEFT_ROTATE:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, -Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, -Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, Speed);
      break;
    case RIGHT_ROTATE:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, -Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, -Speed);
      break;
    // case LEFT_FORWARD:
    //   setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, 0);
    //   setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, Speed);
    //   setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, Speed);
    //   setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, 0);
    //   break;
    // case RIGHT_BACKWARD:
    //   setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, 0);
    //   setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, -Speed);
    //   setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, -Speed);
    //   setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, 0);
    //   break;
    // case RIGHT_FORWARD:
    //   setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, Speed);
    //   setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, 0);
    //   setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, 0);
    //   setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, Speed);
    //   break;
    // case LEFT_BACKWARD:
    //   setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, -Speed);
    //   setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, 0);
    //   setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, 0);
    //   setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, -Speed);
    //   break;
    default:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, 0);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, 0);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, 0);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, 0);
      break;
  }
}

/**
 * @brief 设置RGB显示的颜色 Set RGB display color
 * @param color: 显示的颜色 Set the color
 * @retval 无 None
 */
void setRGBColor(ColorType color) {
  switch (color) {
    case RED:
      RGB.setPixelColor(0, RGB.Color(255, 0, 0));
      RGB.show();
      break;
    case GREEN:
      RGB.setPixelColor(0, RGB.Color(0, 255, 0));
      RGB.show();
      break;
    case BLUE:
      RGB.setPixelColor(0, RGB.Color(0, 0, 255));
      RGB.show();
      break;
    case YELLOW:
      RGB.setPixelColor(0, RGB.Color(255, 255, 0));
      RGB.show();
      break;
    case MAGENTA:
      RGB.setPixelColor(0, RGB.Color(255, 0, 255));
      RGB.show();
      break;
    case CYAN:
      RGB.setPixelColor(0, RGB.Color(0, 255, 255));
      RGB.show();
      break;
    case WHITE:
      RGB.setPixelColor(0, RGB.Color(255, 255, 255));
      RGB.show();
      break;
    default:
      RGB.setPixelColor(0, RGB.Color(0, 0, 0));
      RGB.show();
      break;
  }
}

/**
 * @brief 设置蜂鸣器声音 Set buzzer sound
 * @param 无 None
 * @retval 无 None
 */
void setBuzzerSound() {
  for (int i = 0; i < 50; i++) {
    digitalWrite(BUZZER_PIN, HIGH);
    delay(1);
    digitalWrite(BUZZER_PIN, LOW);
    delay(1);
  }
}

/**
 * @brief 设置Logo呼吸效果 Set the Logo breathing effect
 * @param delayTime: 延时时间 Delay time
 * @param increment: 亮度递增数字 Brightness variation
 * @retval 无 None
 */
void setLogoBreath(unsigned int delayTime, unsigned int increment) {
  for (int Brightness = 0; Brightness <= 4095; Brightness += increment) {
    pwm.setPWM(LED_PIN, 0, Brightness);
    delay(delayTime);
  }
  for (int Brightness = 4095; Brightness >= 0; Brightness -= increment) {
    pwm.setPWM(LED_PIN, 0, Brightness);
    delay(delayTime);
  }
}

/**
 * @brief 红外遥控小车 Infrared control car
 * @param IrValue: 红外遥控器解析的键值 Infrared remote control key value
 * @retval 无 None
 */
void IR_Control(uint8_t IrValue) {
  switch (IrValue) {
    case Power:
      setCarMove(STOP, 0);
      setRGBColor(BLACK);
      break;
    case RGB_Light:
      uRgbState++;
      uRgbState = uRgbState % 8;
      setRGBColor(uRgbState);
      break;
    case Buzzer:
      setBuzzerSound();
      break;
    case CarForward:
      setCarMove(FORWARD, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case CarBackward:
      setCarMove(BACKWARD, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case CarLeft:
      setCarMove(LEFT, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case CarRight:
      setCarMove(RIGHT, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case CarLeftSpin:
      setCarMove(LEFT_ROTATE, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case CarRightSpin:
      setCarMove(RIGHT_ROTATE, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case Add:
      if (iCarSpeed > 255) {
        iCarSpeed = 200;
      } else if (iCarSpeed < 50) {
        iCarSpeed = 50;
      } else {
        iCarSpeed += 15;
      }
      break;
    case Sub:
      if (iCarSpeed > 255) {
        iCarSpeed = 200;
      } else if (iCarSpeed < 50) {
        iCarSpeed = 50;
      } else {
        iCarSpeed -= 15;
      }
      break;
    case Number_0: Serial.println("Number_0"); break;
    case Number_1: Serial.println("Number_1"); break;
    case Number_2: Serial.println("Number_2"); break;
    case Number_3: Serial.println("Number_3"); break;
    case Number_4: Serial.println("Number_4"); break;
    case Number_5: Serial.println("Number_5"); break;
    case Number_6: Serial.println("Number_6"); break;
    case Number_7: Serial.println("Number_7"); break;
    case Number_8: Serial.println("Number_8"); break;
    case Number_9: Serial.println("Number_9"); break;
    default: break;
  }
}

/**
 * @brief 接收指定格式的数据 Receives data in the specified format
 * @param 无 None
 * @retval 接收指定数据 Received specified data
 */
char* recData() {
  static char Data_Buffer[BUFFER_SIZE];
  static char Rx_Buffer[BUFFER_SIZE];

  if (Serial.available() > 0) {
    char SerialData = Serial.read();
    if (SerialData == '$') {
      memset(Rx_Buffer, 0, sizeof(Rx_Buffer));
      memset(Data_Buffer, 0, sizeof(Data_Buffer));
      Data_Flag = 1;
      Rx_Index = 0;
    } else if (Data_Flag == 1 && SerialData == '#') {
      if (Rx_Index < BUFFER_SIZE) {
        memcpy(Data_Buffer, Rx_Buffer, Rx_Index);
        memset(Rx_Buffer, 0, sizeof(Rx_Buffer));
        Rx_Index = 0;
        Data_Flag = 0;
        // Serial.println(Data_Buffer);
        return Data_Buffer;
      } else {
        // Serial.println("Rx_Buffer is full!");
        memset(Rx_Buffer, 0, sizeof(Rx_Buffer));
        Rx_Index = 0;
        Data_Flag = 0;
      }
    } else {
      if (Rx_Index < BUFFER_SIZE) {
        Rx_Buffer[Rx_Index++] = SerialData;
      } else {
        // Serial.println("Rx_Buffer is full!");
        memset(Rx_Buffer, 0, sizeof(Rx_Buffer));
        Rx_Index = 0;
        Data_Flag = 0;
      }
    }
  }
  return nullptr;
}

/**
 * @brief 将数据分离到一个新的数组中 Separate the data into a new array
 * @param dataBuffer: 要分离的数据 The data to be separated
 * @param dataArray: 分离后的数据 The data after separation
 * @param dataArraySize: 分离数据的大小 The size of the separated data
 * @retval 无 None
 */
void splitDataAndSave(char* dataBuffer, char** dataArray, int& dataArraySize) {
  char* token = strtok(dataBuffer, ",");
  int index = 0;
  while (token != NULL) {
    dataArray[index] = token;
    token = strtok(NULL, ",");
    index++;
  }
  dataArraySize = index;
}

/**
 * @brief 处理后解析串口数据 Parse the serial port data after processing
 * @param dataBuffer: 分离后的数据 The data after separation
 * @retval 无 None
 */
void parseSerialData(char* dataBuffer) {
  if (dataBuffer != nullptr) {
    // Serial.println(dataBuffer);
    if (isalpha(dataBuffer[0])) {
      if (dataBuffer[0] == 'B') {
        memcpy(Data_Servo, dataBuffer + 1, 3);
        uCurServoAngle = strtol(Data_Servo, NULL, 10);
      }
      // memcpy(Data_Servo, dataBuffer + 1, 3);
      // uCurServoAngle = strtol(Data_Servo, NULL, 10);
      // Serial.print("Servo angle:");
      // Serial.println(strtol(Data_Servo, NULL, 10));
    } else {
      splitDataAndSave(dataBuffer, Data_Array, DataArraySize);
      // Serial.print("Car state:");
      // Serial.println(strtol(Data_Array[0], NULL, 10));
      uCurCarState = strtol(Data_Array[0], NULL, 10);  // Control the car status
    }
    memset(Data_Servo, 0, sizeof(Data_Servo));
    memset(Data_Array, 0, sizeof(Data_Array));
  }
}

/**
 * @brief 获取按键状态 Get key(button) status
 * @param pin: 按键控制引脚 Control key(button) pins
 * @retval 按键状态 Key(button) Status
 */
int getKeyState(uint8_t pin) {
  if (digitalRead(pin) == LOW) {
    delay(20);
    if (digitalRead(pin) == LOW) {
      while (digitalRead(pin) == LOW)
        ;
      return Press_KEY;
    }
    return Release_KEY;
  } else {
    return Release_KEY;
  }
}

/**
 * @brief 设置舵机旋转角度 Set the servo rotation angle
 * @param servoPin: 舵机控制引脚 Servo control pin
 * @param angle: 舵机旋转角度 Servo rotation angle
 * @retval 无 None
 */
void setServoAngle(uint8_t servoPin, int angle) {
  angle = 180 - angle;
  if (angle > 145) {
    angle = 145;
  }
  if (angle < 35) {
    angle = 35;
  }
  long pulseWidth = map(angle, SERVO_MIN_ANGLE, SERVO_MAX_ANGLE, SERVO_MIN_PULSE_WIDTH, SERVO_MAX_PULSE_WIDTH);
  long PWM_Value = pulseWidth * 4096 / SERVO_PULSE_WIDTH_CYCLE;
  pwm.setPWM(servoPin, 0, PWM_Value);
}

/**
 * @brief WiFi遥控小车 WiFi control car function
 * @param 无 None
 * @retval 无 None
 */
void WiFi_Control() {
  parseSerialData(recData());  // Parse the serial port data after processing
  // Print the car status and control the car
  if (uCurCarState != uPreCarState) {
    setCarMove(uCurCarState, iCarSpeed);
    uPreCarState = uCurCarState;
  }
  // Print and control the Servo roate angle
  if (uCurServoAngle != uPreServoAngle) {
    setServoAngle(Servo1_PIN, uCurServoAngle);
    uPreServoAngle = uCurServoAngle;
  }
}

/**
 * @brief 设置小车遥控模式 Set the car remote control mode
 * @param 无 None
 * @retval 无 None
 */
void set_Car_Mode() {
  for (int i = 1; i < 500; i++) {
    if (getKeyState(KEY_PIN) == Press_KEY) {
      KEY_Value++;
      KEY_Value = KEY_Value % 2;
      setBuzzerSound();
    }
    if (KEY_Value == 0) {
      Car_Mode = WIFI_Control_Car;
      setRGBColor(WHITE);
    }
    if (KEY_Value == 1) {
      Car_Mode = IR_Control_Car;
      setRGBColor(RED);
    }
    delay(10);
  }
}